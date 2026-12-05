"""Contract tests for the version-2 competency claim identity and record (plan §5 F-03).

The card proves four things here.

1. **V1 stays untouched and readable.** `CONTRACT_SCHEMA_VERSION` is still 1, both D-04 prefix
   vocabularies are exactly the documented v1 tuples, every v1 identifier still validates, and a v1
   document still decodes at version 1. Adding `claim:` removed no prefix and re-spelled none.
2. **One v2 grammar, no fallback.** `ClaimId` accepts only `claim:` plus a lowercase UUIDv7. A
   call-scoped temporary id, an uppercase or v4 UUID, a canonical slug, another record's prefix and
   every prefixed lookalike are refused, and the boundary helper's typed `INVALID_DOCUMENT` failure
   never repeats the submitted value. `PersistedId` deliberately stays the v1 union, so nothing
   reaches a claim identifier through a widened v1 grammar.
3. **The record is private, typed and unassessed.** It names its skill, scope, asserted level, basis
   and source links, keeps documented and self-reported claims distinguishable, and rejects every
   owner, journey, profile and assessment field `extra="forbid"` could otherwise hide.
4. **All four claim edges are exercised.** `CLAIM_RELATION_ENDPOINTS` must match the IDD §3.3
   rows — `CLAIMS_COMPETENCY` and the evidence edges pointing at the claim, `ABOUT_SKILL` stated by
   it — and `claim_edge_endpoints` builds each ordered pair with the claim on its documented end.
   `knowledge.py`'s endpoint table still maps `CompetencyClaim` to no prefix, which is I1.14's card,
   not this one; the last test proves that table is the *only* remaining blocker and records the
   exact state a reviewer can verify.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import TypeAdapter, ValidationError

from roleward.engine.contracts.base import CONTRACT_SCHEMA_VERSION
from roleward.engine.contracts.claim import (
    CLAIM_RELATION_ENDPOINTS,
    CLAIM_SCHEMA_VERSION,
    ClaimBasis,
    CompetencyClaim,
    claim_edge_endpoints,
    parse_claim_id,
    validate_claim_set,
)
from roleward.engine.contracts.enums import ErrorCode, RelationType
from roleward.engine.contracts.ids import (
    CANONICAL_ID_PREFIXES,
    CLAIM_ID_PATTERN,
    INSTANCE_ID_PREFIXES,
    ClaimId,
    ExperienceId,
    InstanceId,
    PersistedId,
    ProfileId,
    is_claim_id,
    is_instance_id,
)
from roleward.engine.contracts.knowledge import (
    ENDPOINT_KIND_PREFIXES,
    UNDEFINED_ENDPOINT_KINDS,
    UNREPRESENTABLE_RELATIONS,
    ContractValidationError,
    EndpointKind,
    KnowledgeStatus,
    Relation,
    RelationBasis,
    Skill,
)
from roleward.engine.contracts.profile import Experience

#: A syntactically valid lowercase UUIDv7 shared by the identifier fixtures.
UUID7 = "0190f3a0-1111-7000-8000-abcdefabcdef"

#: A second UUIDv7, for change sets that must hold two distinct claims.
OTHER_UUID7 = "0190f3a0-5555-7000-8000-abcdefabcdef"

#: A valid version-2 claim identifier.
CLAIM_ID = f"claim:{UUID7}"

#: Synthetic v1 identifiers the four claim rows need at their other end.
PROFILE_ID = "profile:0190f3a0-2222-7000-8000-abcdefabcdef"
EVIDENCE_ID = "evidence:0190f3a0-4444-7000-8000-abcdefabcdef"
SOURCE_ID = "source:0190f3a0-3333-7000-8000-abcdefabcdef"
SKILL_ID = "skill:api-idempotency"
OTHER_SKILL_ID = "skill:concurrency-fundamentals"

#: A timezone-aware synthetic assertion time.
ASSERTED_AT = datetime(2026, 1, 5, 9, 30, tzinfo=UTC)

#: Standalone validators for the annotated identifier types under test.
CLAIM_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(ClaimId)
INSTANCE_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(InstanceId)
PERSISTED_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(PersistedId)
PROFILE_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(ProfileId)
EXPERIENCE_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(ExperienceId)

#: The four IDD §3.3 rows that take a competency claim, with the end the claim occupies.
EXPECTED_CLAIM_EDGES: dict[RelationType, str] = {
    RelationType.CLAIMS_COMPETENCY: "to_id",
    RelationType.ABOUT_SKILL: "from_id",
    RelationType.SUPPORTS: "to_id",
    RelationType.CONTRADICTS: "to_id",
}


def _claim(
    identifier: str = CLAIM_ID,
    basis: ClaimBasis = ClaimBasis.SOURCE_BACKED,
    source_ids: tuple[str, ...] = (SOURCE_ID,),
    skill_id: str = SKILL_ID,
    objective_id: str | None = None,
) -> CompetencyClaim:
    """Build one synthetic competency claim.

    Args:
        identifier: Claim identifier to validate.
        basis: Whether a stored source states the claim or the learner reported it.
        source_ids: Authorised source records the claim rests on.
        skill_id: Canonical skill the claim is about.
        objective_id: Optional objective the claim answers.

    Returns:
        A validated claim carrying synthetic text only.
    """
    return CompetencyClaim(
        id=identifier,
        skill_id=skill_id,
        objective_id=objective_id,
        scope="Implementing small Python services",
        asserted_level="Working knowledge from a previous team project",
        basis=basis,
        source_ids=source_ids,
        asserted_at=ASSERTED_AT,
    )


def test_v1_contract_version_and_prefix_vocabulary_are_unchanged() -> None:
    """The claim event adds a grammar without moving the v1 version or either prefix tuple."""
    assert CONTRACT_SCHEMA_VERSION == 1
    assert CANONICAL_ID_PREFIXES == (
        "skill",
        "concept",
        "technology",
        "role",
        "objective",
        "resource",
        "exercise",
        "rubric",
    )
    assert INSTANCE_ID_PREFIXES == (
        "journey",
        "profile",
        "experience",
        "requirement",
        "gap",
        "plan",
        "activity",
        "session",
        "attempt",
        "evaluation",
        "evidence",
        "observation",
        "note",
        "pack",
        "source",
        "span",
        "run",
        "event",
    )


def test_every_v1_instance_prefix_still_validates() -> None:
    """No existing stored row loses its grammar: each v1 prefix still accepts a lowercase UUIDv7."""
    for prefix in INSTANCE_ID_PREFIXES:
        value = f"{prefix}:{UUID7}"
        assert INSTANCE_ID_ADAPTER.validate_python(value) == value
        assert PERSISTED_ID_ADAPTER.validate_python(value) == value
        assert is_instance_id(value)


def test_v1_documents_still_decode_at_version_one() -> None:
    """A v1 document decodes exactly as before and still refuses a v2 version value."""
    skill = Skill.model_validate(
        {
            "id": SKILL_ID,
            "label": "API idempotency",
            "definition": "Design operations so a retry does not repeat an unintended effect",
            "status": KnowledgeStatus.PROPOSED,
        }
    )
    assert skill.schema_version == 1
    experience = Experience.model_validate(
        {
            "id": f"experience:{UUID7}",
            "context": "A synthetic internal service",
            "claimed_responsibility": "Added request de-duplication",
            "source_ids": (SOURCE_ID,),
        }
    )
    assert experience.schema_version == 1
    with pytest.raises(ValidationError):
        Skill.model_validate(
            {
                "id": SKILL_ID,
                "label": "API idempotency",
                "definition": "Design operations so a retry does not repeat an unintended effect",
                "status": KnowledgeStatus.PROPOSED,
                "schema_version": 2,
            }
        )


@pytest.mark.parametrize(
    "identifier",
    [
        CLAIM_ID,
        "claim:00000000-0000-7000-8000-000000000000",
        "claim:ffffffff-ffff-7fff-bfff-ffffffffffff",
    ],
)
def test_claim_identifier_accepts_application_issued_uuid7s(identifier: str) -> None:
    """The v2 grammar accepts exactly a `claim:` prefix plus a lowercase UUIDv7."""
    assert CLAIM_ID_ADAPTER.validate_python(identifier) == identifier
    assert is_claim_id(identifier)
    assert parse_claim_id(identifier) == identifier


@pytest.mark.parametrize(
    "value",
    [
        "t1",  # A call-scoped model temporary id.
        "r2",
        "temp-1",
        "claim:api-idempotency",  # A canonical slug behind the claim prefix.
        "claims:0190f3a0-1111-7000-8000-abcdefabcdef",  # A prefixed lookalike.
        f"claim:{UUID7.upper()}",  # An uppercase UUID.
        "claim:0190f3a0-1111-4000-8000-abcdefabcdef",  # A v4 UUID.
        "claim:0190f3a0-1111-7000-c000-abcdefabcdef",  # A non-RFC variant nibble.
        "claim:0190f3a0111170008000abcdefabcdef",  # An unhyphenated UUID.
        f"claim:{UUID7}x",  # Trailing text.
        PROFILE_ID,  # A claim disguised as a profile.
        f"experience:{UUID7}",  # A claim disguised as an experience.
    ],
)
def test_claim_identifier_refuses_temporary_and_lookalike_values(value: str) -> None:
    """Temporary, foreign and malformed values fail, and the typed failure does not echo them."""
    with pytest.raises(ValidationError):
        CLAIM_ID_ADAPTER.validate_python(value)
    assert not is_claim_id(value)
    with pytest.raises(ContractValidationError) as caught:
        parse_claim_id(value)
    assert caught.value.code is ErrorCode.INVALID_DOCUMENT
    assert value not in str(caught.value)


@pytest.mark.parametrize("prefix", CANONICAL_ID_PREFIXES)
def test_claim_identifier_refuses_every_canonical_prefix(prefix: str) -> None:
    """A canonical shared-knowledge prefix is not a claim prefix, whatever follows it."""
    assert not is_claim_id(f"{prefix}:api-idempotency")
    with pytest.raises(ValidationError):
        CLAIM_ID_ADAPTER.validate_python(f"{prefix}:api-idempotency")


@pytest.mark.parametrize("prefix", INSTANCE_ID_PREFIXES)
def test_claim_identifier_refuses_every_v1_instance_prefix(prefix: str) -> None:
    """A v1 instance identifier is not a claim identifier, so no record can swap its type."""
    assert not is_claim_id(f"{prefix}:{UUID7}")
    with pytest.raises(ValidationError):
        CLAIM_ID_ADAPTER.validate_python(f"{prefix}:{UUID7}")


def test_v1_aliases_still_refuse_a_claim_identifier() -> None:
    """The v1 grammars were not widened: no v1 record or relation endpoint accepts a claim id."""
    assert not is_instance_id(CLAIM_ID)
    with pytest.raises(ValidationError):
        INSTANCE_ID_ADAPTER.validate_python(CLAIM_ID)
    with pytest.raises(ValidationError):
        PERSISTED_ID_ADAPTER.validate_python(CLAIM_ID)
    with pytest.raises(ValidationError):
        PROFILE_ID_ADAPTER.validate_python(CLAIM_ID)
    with pytest.raises(ValidationError):
        EXPERIENCE_ID_ADAPTER.validate_python(CLAIM_ID)


@pytest.mark.parametrize("value", [None, 1, 3.5, b"claim:" + UUID7.encode(), {"id": CLAIM_ID}])
def test_claim_identifier_boundary_refuses_non_text_input(value: object) -> None:
    """A document value that is not text is a typed document failure, not a coerced identifier."""
    with pytest.raises(ContractValidationError) as caught:
        parse_claim_id(value)
    assert caught.value.code is ErrorCode.INVALID_DOCUMENT
    assert repr(value) not in str(caught.value)


def test_claim_record_defaults_to_contract_version_two() -> None:
    """A claim carries version 2 and refuses the v1 version value."""
    claim = _claim()
    assert CLAIM_SCHEMA_VERSION == 2
    assert claim.schema_version == 2
    with pytest.raises(ValidationError):
        CompetencyClaim.model_validate({**claim.model_dump(), "schema_version": 1})
    assert (
        CompetencyClaim.model_validate({**claim.model_dump(), "schema_version": 2}).schema_version
        == 2
    )


def test_claim_schema_states_the_v2_version_and_grammar() -> None:
    """The exported schema carries the v2 literal and the claim pattern I1.10 must publish."""
    properties = CompetencyClaim.model_json_schema(mode="validation")["properties"]
    assert properties["schema_version"]["const"] == 2
    assert properties["id"]["pattern"] == CLAIM_ID_PATTERN
    assert "claim" in properties["id"]["pattern"]


def test_claim_record_field_set_is_closed_and_person_free() -> None:
    """The record names exactly its own fields: no owner, journey, profile version or assessment."""
    assert set(CompetencyClaim.model_fields) == {
        "schema_version",
        "id",
        "skill_id",
        "objective_id",
        "scope",
        "asserted_level",
        "basis",
        "source_ids",
        "asserted_at",
    }


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("owner_id", "owner-fixture"),  # Scope is runtime-owned, never payload data.
        ("journey_id", f"journey:{UUID7}"),
        ("profile_id", PROFILE_ID),  # A claim is not a child of a profile version.
        ("experience_id", f"experience:{UUID7}"),
        ("rubric_version", "rubric/v1"),  # Assessment fields belong to Evidence and I4.
        ("method", "pasted_code"),
        ("assistance_level", "unassisted"),
        ("claim_direction", "supports"),
        ("evaluation_id", f"evaluation:{UUID7}"),
        ("evidence_ids", (EVIDENCE_ID,)),
    ],
)
def test_claim_record_refuses_person_scope_profile_and_assessment_fields(
    field: str, value: object
) -> None:
    """An unknown field is a validation failure, so an assessment cannot be stored as a claim."""
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        CompetencyClaim.model_validate({**_claim().model_dump(), field: value})


def test_claim_record_is_frozen() -> None:
    """A claim cannot be mutated after construction, so its identity and links stay fixed."""
    claim = _claim()
    with pytest.raises(ValidationError, match="frozen"):
        claim.asserted_level = "asserted mastery"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("scope", ""),
        ("scope", "   "),
        ("asserted_level", ""),
        ("asserted_level", "   "),
        ("asserted_at", datetime(2026, 1, 5, 9, 30)),  # No timezone.
    ],
)
def test_claim_record_requires_scope_level_and_a_timezone(field: str, value: object) -> None:
    """IDD §3.2 keeps scope and asserted level, and a naive timestamp is not a moment in time."""
    with pytest.raises(ValidationError):
        CompetencyClaim.model_validate({**_claim().model_dump(), field: value})


def test_objective_link_is_optional() -> None:
    """IDD §3.2 makes the objective `if applicable`, so a claim without one is complete."""
    assert _claim().objective_id is None
    objective_id = f"objective:{UUID7}"
    assert _claim(objective_id=objective_id).objective_id == objective_id


def test_source_backed_claim_requires_the_source_it_rests_on() -> None:
    """A documented claim names its source, because IDD §5.1 marks that basis unverified."""
    with pytest.raises(ValidationError, match="must name the source record"):
        _claim(source_ids=())


def test_self_reported_claim_names_no_source_record() -> None:
    """A self-report carries no source link, so it cannot read as documented evidence."""
    with pytest.raises(ValidationError, match="names no source record"):
        _claim(basis=ClaimBasis.SELF_REPORTED, source_ids=(SOURCE_ID,))
    self_reported = _claim(basis=ClaimBasis.SELF_REPORTED, source_ids=())
    assert self_reported.basis is ClaimBasis.SELF_REPORTED
    assert self_reported.source_ids == ()


def test_claim_lists_each_source_once() -> None:
    """A repeated source link is refused so one document cannot be weighted twice."""
    with pytest.raises(ValidationError, match="each source record once"):
        _claim(source_ids=(SOURCE_ID, SOURCE_ID))


def test_claim_change_set_refuses_a_duplicate_identifier() -> None:
    """One identifier is one claim, following the graph and schedule validator precedent."""
    first = _claim()
    second = _claim(identifier=f"claim:{OTHER_UUID7}")
    validate_claim_set([first, second])
    with pytest.raises(ContractValidationError) as caught:
        validate_claim_set([first, second, first])
    assert caught.value.code is ErrorCode.INVALID_DOCUMENT


def test_claim_relations_are_the_four_idd_rows() -> None:
    """Exactly IDD §3.3's four claim rows are known, each with the end the claim occupies."""
    assert dict(CLAIM_RELATION_ENDPOINTS) == EXPECTED_CLAIM_EDGES


@pytest.mark.parametrize(
    ("relation_type", "counterpart_id", "expected"),
    [
        (RelationType.CLAIMS_COMPETENCY, PROFILE_ID, (PROFILE_ID, CLAIM_ID)),
        (RelationType.ABOUT_SKILL, SKILL_ID, (CLAIM_ID, SKILL_ID)),
        (RelationType.SUPPORTS, EVIDENCE_ID, (EVIDENCE_ID, CLAIM_ID)),
        (RelationType.CONTRADICTS, EVIDENCE_ID, (EVIDENCE_ID, CLAIM_ID)),
    ],
)
def test_each_claim_edge_puts_the_claim_on_the_end_the_idd_specifies(
    relation_type: RelationType,
    counterpart_id: str,
    expected: tuple[str, str],
) -> None:
    """All four claim edges accept a v2 claim endpoint beside their v1 counterpart."""
    assert claim_edge_endpoints(relation_type, _claim(), counterpart_id) == expected


def test_claim_edge_refuses_a_relation_without_a_claim_endpoint() -> None:
    """A relation that IDD §3.3 gives no claim end cannot be built from a claim."""
    with pytest.raises(ContractValidationError) as caught:
        claim_edge_endpoints(RelationType.HAS_PREREQUISITE, _claim(), SKILL_ID)
    assert caught.value.code is ErrorCode.INVALID_DOCUMENT
    assert "takes no competency claim endpoint" in str(caught.value)
    for relation_type in {
        RelationType.CLAIMS_COMPETENCY,
        RelationType.ABOUT_SKILL,
        RelationType.SUPPORTS,
        RelationType.CONTRADICTS,
    }:
        assert relation_type.value in str(caught.value)


@pytest.mark.parametrize(
    ("relation_type", "counterpart_id"),
    [
        (RelationType.CLAIMS_COMPETENCY, EVIDENCE_ID),
        (RelationType.SUPPORTS, PROFILE_ID),
        (RelationType.CONTRADICTS, f"journey:{UUID7}"),
        (RelationType.ABOUT_SKILL, PROFILE_ID),
    ],
)
def test_claim_edge_refuses_the_wrong_counterpart_kind(
    relation_type: RelationType, counterpart_id: str
) -> None:
    """IDD §3.3 fixes both ends of a row, so the v1 counterpart kind must be the other endpoint."""
    with pytest.raises(ContractValidationError) as caught:
        claim_edge_endpoints(relation_type, _claim(), counterpart_id)
    assert caught.value.code is ErrorCode.INVALID_DOCUMENT
    assert counterpart_id not in str(caught.value)


def test_about_skill_must_name_the_skill_the_claim_has() -> None:
    """`ABOUT_SKILL` is "Skill being claimed", so the edge and the claim's link must agree."""
    with pytest.raises(ContractValidationError, match="must point at the skill the claim names"):
        claim_edge_endpoints(RelationType.ABOUT_SKILL, _claim(), OTHER_SKILL_ID)
    assert claim_edge_endpoints(RelationType.ABOUT_SKILL, _claim(), SKILL_ID)[1] == SKILL_ID


def test_the_frozen_endpoint_table_is_the_only_claim_edge_blocker() -> None:
    """The claim layer accepts all four rows; only `knowledge.py`'s v1 table still refuses them.

    `ENDPOINT_KIND_PREFIXES` is I1.14's to extend with the v2 prefix, so this test proves the state
    rather than editing it: while the mapping is absent, the four rows stay unrepresentable and a v1
    `Relation` still refuses a claim endpoint; once I1.14 adds the prefix, the rows leave the
    unrepresentable set and this test says so instead of failing.
    """
    claim_rows = set(EXPECTED_CLAIM_EDGES)
    if ENDPOINT_KIND_PREFIXES[EndpointKind.COMPETENCY_CLAIM] is None:
        assert UNDEFINED_ENDPOINT_KINDS == {EndpointKind.COMPETENCY_CLAIM}
        assert set(UNREPRESENTABLE_RELATIONS) == claim_rows
        with pytest.raises(ValidationError):
            Relation(
                type=RelationType.SUPPORTS,
                from_id=EVIDENCE_ID,
                to_id=CLAIM_ID,
                basis=RelationBasis.EXPLICIT,
                status=KnowledgeStatus.PROPOSED,
            )
        return
    assert not (claim_rows & set(UNREPRESENTABLE_RELATIONS))
