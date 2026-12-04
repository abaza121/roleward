"""Contract primitive tests: strict models, identifiers, scope and enum closure.

These tests prove the B1 acceptance items that do not need the committed schema set: unknown fields
are rejected, models are frozen, the version is a literal, both D-04 identifier grammars hold, a
call-scoped temporary ID cannot become a persisted identifier, `Scope` has no defaults, and every
enumeration is closed with the members its cited specification names.
"""

from __future__ import annotations

import inspect
from enum import StrEnum

import pytest
from pydantic import TypeAdapter, ValidationError

from roleward.engine.contracts import enums
from roleward.engine.contracts.base import CONTRACT_SCHEMA_VERSION, StrictModel
from roleward.engine.contracts.ids import (
    CANONICAL_ID_MAX_LENGTH,
    CANONICAL_ID_PREFIXES,
    INSTANCE_ID_PREFIXES,
    CanonicalId,
    InstanceId,
    JourneyId,
    PersistedId,
    RunId,
    SkillId,
    is_canonical_id,
    is_instance_id,
    normalise_canonical_id,
)
from roleward.engine.contracts.scope import Scope

#: A syntactically valid lowercase UUIDv7 shared by the identifier tests.
UUID7 = "0190f3a0-1111-7000-8000-abcdefabcdef"

#: Standalone validators for the annotated string types under test.
SKILL_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(SkillId)
INSTANCE_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(InstanceId)
JOURNEY_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(JourneyId)
RUN_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(RunId)
CANONICAL_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(CanonicalId)
PERSISTED_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(PersistedId)


class SampleContract(StrictModel):
    """Smallest possible concrete contract, used to exercise the shared base rules."""

    label: str


def test_contract_model_rejects_unknown_fields() -> None:
    """A field nobody defined is a validation failure, not silently ignored input."""
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        SampleContract.model_validate({"label": "example", "unexpected": True})


def test_contract_model_is_frozen() -> None:
    """An instance cannot be mutated after construction."""
    contract = SampleContract(label="example")
    with pytest.raises(ValidationError, match="frozen"):
        contract.label = "changed"


def test_schema_version_defaults_to_current_version() -> None:
    """A model always carries the one wire contract version."""
    assert SampleContract(label="example").schema_version == CONTRACT_SCHEMA_VERSION


def test_schema_version_is_a_literal_one() -> None:
    """Another version is rejected instead of being coerced to the current one."""
    with pytest.raises(ValidationError):
        SampleContract.model_validate({"label": "example", "schema_version": 2})


def test_canonical_ids_normalise_case_and_unicode_width() -> None:
    """NFKC and ASCII lowercasing run before the grammar check (D-04)."""
    assert normalise_canonical_id("ＳＫＩＬＬ：ＡＰＩ-IDEMPOTENCY") == "skill:api-idempotency"
    assert SKILL_ID_ADAPTER.validate_python("skill:API-IDEMPOTENCY") == "skill:api-idempotency"
    assert SKILL_ID_ADAPTER.validate_python("ＳＫＩＬＬ：ＡＰＩ") == "skill:api"


@pytest.mark.parametrize(
    "value",
    [
        "skill:api",
        "skill:api-idempotency",
        "skill:http2",
        "skill:12-factor",
    ],
)
def test_canonical_grammar_accepts_slug_values(value: str) -> None:
    """The canonical slug grammar accepts D-04's lowercase hyphen-joined form."""
    assert SKILL_ID_ADAPTER.validate_python(value) == value
    assert is_canonical_id(value)


@pytest.mark.parametrize(
    "value",
    [
        "t1",
        "r2",
        "api-idempotency",
        "skill:",
        "skill:api_idempotency",
        "skill:api--idempotency",
        "skill:-api",
        "skill:api-",
        "skill:api idempotency",
        "skill:api/or",
    ],
)
def test_canonical_grammar_rejects_invalid_values(value: str) -> None:
    """Malformed slugs, missing prefixes, foreign prefixes and temporary IDs are rejected."""
    with pytest.raises(ValidationError):
        SKILL_ID_ADAPTER.validate_python(value)
    assert not is_canonical_id(value)


def test_canonical_id_length_cap_applies_after_normalisation() -> None:
    """The 64-character cap includes the prefix and is enforced on the normalised value."""
    longest_slug = "a" * (CANONICAL_ID_MAX_LENGTH - len("skill:"))
    assert len(f"skill:{longest_slug}") == CANONICAL_ID_MAX_LENGTH
    assert SKILL_ID_ADAPTER.validate_python(f"skill:{longest_slug}") == f"skill:{longest_slug}"
    with pytest.raises(ValidationError):
        SKILL_ID_ADAPTER.validate_python(f"skill:{longest_slug}a")


@pytest.mark.parametrize("prefix", INSTANCE_ID_PREFIXES)
def test_instance_grammar_accepts_every_documented_prefix(prefix: str) -> None:
    """Each D-04 instance prefix accepts a lowercase UUIDv7 through the shared grammar."""
    value = f"{prefix}:{UUID7}"
    assert INSTANCE_ID_ADAPTER.validate_python(value) == value
    assert is_instance_id(value)


@pytest.mark.parametrize(
    "value",
    [
        "journey:0190F3A0-1111-7000-8000-ABCDEFABCDEF",
        "journey:0190f3a0-1111-6000-8000-abcdefabcdef",
        "journey:0190f3a0-1111-7000-c000-abcdefabcdef",
        "journey:0190f3a0111170008000abcdefabcdef",
        "journey:not-a-uuid",
        "t1",
        "r2",
        "skill:api-idempotency",
        f"unknown:{UUID7}",
    ],
)
def test_instance_grammar_rejects_non_v7_uppercase_and_temporary_ids(value: str) -> None:
    """Uppercase UUIDs, other versions, other variants, foreign prefixes and temp IDs fail."""
    with pytest.raises(ValidationError):
        INSTANCE_ID_ADAPTER.validate_python(value)
    assert not is_instance_id(value)


def test_narrowed_id_aliases_reject_another_type_prefix() -> None:
    """A focused alias accepts only its own prefix, so records cannot swap types."""
    with pytest.raises(ValidationError):
        JOURNEY_ID_ADAPTER.validate_python(f"run:{UUID7}")
    with pytest.raises(ValidationError):
        RUN_ID_ADAPTER.validate_python(f"journey:{UUID7}")
    with pytest.raises(ValidationError):
        SKILL_ID_ADAPTER.validate_python("concept:api")
    assert RUN_ID_ADAPTER.validate_python(f"run:{UUID7}") == f"run:{UUID7}"
    assert CANONICAL_ID_ADAPTER.validate_python("concept:api") == "concept:api"


def test_persisted_id_accepts_both_grammars_and_rejects_temporary_ids() -> None:
    """Exactly D-04's two grammars are persistable; a model-proposed temp ID is not."""
    assert PERSISTED_ID_ADAPTER.validate_python("skill:api-idempotency") == "skill:api-idempotency"
    assert PERSISTED_ID_ADAPTER.validate_python(f"plan:{UUID7}") == f"plan:{UUID7}"
    for temporary_id in ("t1", "r2", "temp-1"):
        with pytest.raises(ValidationError):
            PERSISTED_ID_ADAPTER.validate_python(temporary_id)


def test_canonical_grammar_covers_every_documented_prefix() -> None:
    """Every D-04 canonical prefix passes the shared canonical grammar."""
    for prefix in CANONICAL_ID_PREFIXES:
        value = f"{prefix}:example"
        assert CANONICAL_ID_ADAPTER.validate_python(value) == value


def test_scope_requires_an_explicit_journey_and_owner() -> None:
    """`Scope` has no defaults: an absent journey is stated as `None`, never implied."""
    with pytest.raises(ValidationError):
        Scope.model_validate({"owner_id": "owner-fixture"})
    with pytest.raises(ValidationError):
        Scope.model_validate({"journey_id": None})
    owner_scoped = Scope(owner_id="owner-fixture", journey_id=None)
    assert owner_scoped.journey_id is None
    journey_scoped = Scope(owner_id="owner-fixture", journey_id=f"journey:{UUID7}")
    assert journey_scoped.journey_id == f"journey:{UUID7}"


def test_scope_rejects_payload_fields_and_is_frozen() -> None:
    """An untrusted payload cannot add scope keys, and an existing scope cannot be mutated."""
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        Scope.model_validate(
            {"owner_id": "owner-fixture", "journey_id": None, "owner_from_payload": "someone"}
        )
    scope = Scope(owner_id="owner-fixture", journey_id=None)
    with pytest.raises(ValidationError, match="frozen"):
        scope.owner_id = "other-owner"


def test_scope_rejects_an_empty_owner_and_a_non_journey_id() -> None:
    """An owner cannot be blank and a journey field only accepts the journey grammar."""
    with pytest.raises(ValidationError):
        Scope(owner_id="", journey_id=None)
    with pytest.raises(ValidationError):
        Scope.model_validate({"owner_id": "owner-fixture", "journey_id": f"plan:{UUID7}"})


def test_error_codes_are_the_engine_spec_set_plus_the_two_d06_codes() -> None:
    """The closed error vocabulary is exactly the ten documented codes plus the two D-06 codes."""
    assert {code.value for code in enums.ErrorCode} == {
        "SOURCE_UNAVAILABLE",
        "INVALID_DOCUMENT",
        "INVALID_MODEL_OUTPUT",
        "UNKNOWN_REFERENCE",
        "AMBIGUOUS_ENTITY",
        "POLICY_REJECTED",
        "STALE_VERSION",
        "BUDGET_EXCEEDED",
        "PROVIDER_UNAVAILABLE",
        "ACCESS_DENIED",
        "NOT_FOUND",
        "IDEMPOTENCY_CONFLICT",
    }
    assert len(enums.ErrorCode) == 12


def test_relation_vocabulary_matches_idd_section_3() -> None:
    """Every IDD relation type is present, including the two cycle-friendly advisory types."""
    assert {relation.value for relation in enums.RelationType} == {
        "REQUIRES",
        "MAPS_TO_SKILL",
        "HAS_PREREQUISITE",
        "IS_SPECIALISATION_OF",
        "RELATED_TO",
        "TRANSFERABLE_TO",
        "USES_TECHNOLOGY",
        "HAS_EXPERIENCE",
        "CLAIMS_COMPETENCY",
        "ABOUT_SKILL",
        "SUPPORTS",
        "CONTRADICTS",
        "TARGETS",
        "TEACHES",
        "ASSESSES",
        "EVALUATES",
        "REVEALS",
        "ADDRESSES",
    }
    assert len(enums.RelationType) == 18


def test_status_and_learning_vocabularies_match_their_specifications() -> None:
    """Operation, workflow, skill, coverage and rubric vocabularies stay closed to spec values."""
    assert {status.value for status in enums.OperationStatus} == {
        "complete",
        "needs_input",
        "partial",
        "failed",
    }
    assert {status.value for status in enums.WorkflowStatus} == {
        "pending",
        "running",
        "awaiting_review",
        "validated",
        "committed",
        "failed",
        "cancelled",
    }
    assert {state.value for state in enums.SkillState} == {
        "not_assessed",
        "familiar",
        "practising",
        "demonstrated",
        "needs_review",
    }
    assert {state.value for state in enums.CoverageState} == {
        "covered",
        "partial",
        "missing",
        "conflicting",
    }
    assert {outcome.value for outcome in enums.RubricOutcome} == {
        "met",
        "partially_met",
        "not_met",
        "insufficient_evidence",
    }


def test_every_enum_in_enums_module_is_a_closed_str_enum() -> None:
    """Every declared vocabulary is a `StrEnum` with unique string values and no aliases."""
    discovered = [
        member
        for _, member in inspect.getmembers(enums, inspect.isclass)
        if member.__module__ == enums.__name__
    ]
    assert discovered, "the contract enums module defines at least one vocabulary"
    for enum_type in discovered:
        assert issubclass(enum_type, StrEnum), f"{enum_type.__name__} must be a StrEnum"
        members = list(enum_type)
        assert len(members) == len(enum_type.__members__), f"{enum_type.__name__} has aliases"
        assert len({member.value for member in members}) == len(members)
        assert all(isinstance(member, str) for member in members)
        assert all(member.value == str(member) for member in members)
