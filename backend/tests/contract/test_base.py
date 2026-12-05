"""Contract primitive tests: strict models, identifiers, scope, enum closure and the wire grammar.

These tests prove the B1 acceptance items that do not need the committed schema set: unknown fields
are rejected, models are frozen, the version is a literal, both D-04 identifier grammars hold, a
call-scoped temporary ID cannot become a persisted identifier, `Scope` has no defaults, and every
enumeration is closed with the members its cited specification names. They also prove the committed
JSON Schema states the same ID grammar it enforces (F-05), so a generated client can reject a value
the engine would reject.
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Iterator
from enum import StrEnum
from typing import Final, cast

import pytest
from pydantic import TypeAdapter, ValidationError

from roleward.engine.contracts import enums, schema_manifest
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


def test_error_codes_are_the_engine_spec_set_plus_the_two_d06_codes_and_internal() -> None:
    """The closed vocabulary is the ten documented codes, the two D-06 codes and `INTERNAL`.

    H1 adds `UNAUTHENTICATED` to the same set: a refused session needs a typed code and D-06
    reserves `ACCESS_DENIED` for an authenticated caller that may not perform an action. CP9 adds
    the two transport codes, `PAYLOAD_TOO_LARGE` and `UNSUPPORTED_MEDIA_TYPE`, so a body-gate
    refusal no longer borrows `INVALID_DOCUMENT` for a status its one row does not map. Every
    addition is additive, so the asserted set grows by exactly the added members and no existing
    member changes.
    """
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
        "UNAUTHENTICATED",
        "NOT_FOUND",
        "IDEMPOTENCY_CONFLICT",
        "INTERNAL",
        "PAYLOAD_TOO_LARGE",
        "UNSUPPORTED_MEDIA_TYPE",
    }
    assert len(enums.ErrorCode) == 16


def test_the_frozen_v1_error_vocabulary_is_the_published_fourteen() -> None:
    """The v1 schema grammar stays the fourteen committed values, in their published order."""
    assert enums.V1_ERROR_CODES == (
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
        "UNAUTHENTICATED",
        "NOT_FOUND",
        "IDEMPOTENCY_CONFLICT",
        "INTERNAL",
    )
    assert len(enums.V1_ERROR_CODES) == len(set(enums.V1_ERROR_CODES)) == 14
    assert set(enums.V1_ERROR_CODES) == {code.value for code in enums.ErrorCode} - {
        "PAYLOAD_TOO_LARGE",
        "UNSUPPORTED_MEDIA_TYPE",
    }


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


# The D-04 grammars below are quoted as literals rather than imported from `ids.py`: this test is
# the wire-contract copy, so changing the grammar has to update both places deliberately.

#: Slug body of a canonical identifier.
SLUG_REGEX: Final[str] = r"[a-z0-9]+(?:-[a-z0-9]+)*"

#: Lowercase UUIDv7 body of an instance identifier.
UUID7_REGEX: Final[str] = r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"

#: Canonical prefixes D-04 allows, in the order `ids.py` declares them.
CANONICAL_PREFIXES_REGEX: Final[str] = (
    "skill|concept|technology|role|objective|resource|exercise|rubric"
)

#: Instance prefixes D-04 allows.
INSTANCE_PREFIXES_REGEX: Final[str] = (
    "journey|profile|experience|requirement|gap|plan|activity|session|attempt|evaluation|evidence"
    "|observation|note|pack|source|span|run|event"
)

#: Marker a string branch contributes when it declares no `pattern`, so a missing grammar fails the
#: equality assertion instead of quietly shortening the tuple.
NO_PATTERN: Final[str] = "<no pattern>"

#: `*_id` fields that are deliberately not D-04 values: an owner comes from the authenticated
#: principal and a commit ID is a git object name, so neither may borrow the identifier grammar.
NON_D04_ID_FIELDS: Final[frozenset[str]] = frozenset({"owner_id", "commit_id"})

#: Exact `pattern` values the committed schemas must declare, quoted from D-04
#: (plan section 17.2): a narrowed canonical type, the shared canonical and instance grammars, a
#: union of two canonical types, a union of both grammars and an optional identifier.
EXPORTED_ID_PATTERNS: Final[tuple[tuple[str, str, tuple[str, ...]], ...]] = (
    ("Skill.json", "id", (rf"^skill:{SLUG_REGEX}$",)),
    ("Concept.json", "id", (rf"^concept:{SLUG_REGEX}$",)),
    ("Technology.json", "id", (rf"^technology:{SLUG_REGEX}$",)),
    ("SharedEntity.json", "id", (rf"^(?:{CANONICAL_PREFIXES_REGEX}):{SLUG_REGEX}$",)),
    ("LearningObjective.json", "id", (rf"^objective:{SLUG_REGEX}$",)),
    (
        "LearningObjective.json",
        "target_id",
        (rf"^skill:{SLUG_REGEX}$", rf"^concept:{SLUG_REGEX}$"),
    ),
    ("Journey.json", "id", (rf"^journey:{UUID7_REGEX}$",)),
    ("Scope.json", "journey_id", (rf"^journey:{UUID7_REGEX}$",)),
    (
        "Relation.json",
        "from_id",
        (
            rf"^(?:{CANONICAL_PREFIXES_REGEX}):{SLUG_REGEX}$",
            rf"^(?:{INSTANCE_PREFIXES_REGEX}):{UUID7_REGEX}$",
        ),
    ),
    ("Evidence.json", "skill_id", (rf"^skill:{SLUG_REGEX}$",)),
    ("Evidence.json", "objective_id", (rf"^objective:{SLUG_REGEX}$",)),
    ("Activity.json", "id", (rf"^activity:{UUID7_REGEX}$",)),
)


def _json_object(value: object) -> dict[str, object] | None:
    """Narrow one parsed JSON value to a string-keyed mapping.

    Args:
        value: Parsed JSON value of unknown shape.

    Returns:
        The value when it is a JSON object, otherwise `None`. JSON object keys are strings by the
        grammar itself, so the cast restates the JSON shape rather than hiding a type error.
    """
    if not isinstance(value, dict):
        return None
    return cast("dict[str, object]", value)


def _json_array(value: object) -> list[object] | None:
    """Narrow one parsed JSON value to a list of values.

    Args:
        value: Parsed JSON value of unknown shape.

    Returns:
        The value when it is a JSON array, otherwise `None`. The element type stays `object`
        because a JSON array is heterogeneous by construction.
    """
    if not isinstance(value, list):
        return None
    return cast("list[object]", value)


def _is_id_field(field_name: str) -> bool:
    """Report whether an exported property name denotes an identifier.

    Args:
        field_name: JSON property name from a committed schema.

    Returns:
        True for `id` itself and for every `*_id` field.
    """
    return field_name == "id" or field_name.endswith("_id")


def _string_branches(property_schema: object) -> list[dict[str, object]]:
    """Collect the string alternatives one exported property schema declares.

    Args:
        property_schema: Schema of a single property, which may be a plain string, a union of
            `anyOf`/`oneOf` branches or an `allOf`-constrained string.

    Returns:
        One mapping per string alternative in document order, empty when the property is not a
        string.
    """
    schema = _json_object(property_schema)
    if schema is None:
        return []
    branches: list[dict[str, object]] = []
    for keyword in ("anyOf", "oneOf", "allOf"):
        alternatives = _json_array(schema.get(keyword))
        if alternatives is not None:
            for alternative in alternatives:
                branches.extend(_string_branches(alternative))
    if schema.get("type") == "string":
        branches.append(schema)
    return branches


def _declared_patterns(property_schema: object) -> tuple[str, ...]:
    """Return the `pattern` each string alternative of one property declares.

    Args:
        property_schema: Schema of a single exported property.

    Returns:
        One entry per string alternative, in document order; a branch without a `pattern`
        contributes `NO_PATTERN` so a missing grammar is visible to an assertion.
    """
    patterns: list[str] = []
    for branch in _string_branches(property_schema):
        pattern = branch.get("pattern")
        patterns.append(pattern if isinstance(pattern, str) else NO_PATTERN)
    return tuple(patterns)


def _exported_id_fields(document: object) -> Iterator[tuple[str, object]]:
    """Yield every identifier property anywhere in one committed schema document.

    Args:
        document: Parsed JSON Schema text of one exported contract.

    Returns:
        Each identifier field name with its own exported schema, including fields nested inside a
        `$defs` entry, an array item schema or a union branch.
    """
    array = _json_array(document)
    if array is not None:
        for item in array:
            yield from _exported_id_fields(item)
        return
    schema = _json_object(document)
    if schema is None:
        return
    properties = _json_object(schema.get("properties"))
    if properties is not None:
        for field_name, field_schema in properties.items():
            if _is_id_field(field_name):
                yield field_name, field_schema
            # A record property can itself hold records, arrays or unions with identifier fields.
            yield from _exported_id_fields(field_schema)
    for keyword, value in schema.items():
        if keyword != "properties":
            yield from _exported_id_fields(value)


def _committed_property(file_name: str, field_name: str) -> object:
    """Return one property schema from a committed contract file.

    Args:
        file_name: File name inside `contracts/schema/v1/`, for example `Skill.json`.
        field_name: Top-level JSON property name expected in that file.

    Returns:
        The property's exported schema.

    Raises:
        AssertionError: If the file or the property is missing from the committed set.
    """
    path = schema_manifest.SCHEMA_V1_DIRECTORY / file_name
    assert path.is_file(), f"{file_name} is missing from the committed schema set"
    document = _json_object(json.loads(path.read_text(encoding="utf-8")))
    assert document is not None, f"{file_name} is not a JSON object"
    properties = _json_object(document.get("properties"))
    assert properties is not None, f"{file_name} declares no properties"
    assert field_name in properties, f"{file_name} does not export {field_name}"
    return properties[field_name]


def test_every_exported_id_field_carries_the_d04_grammar() -> None:
    """No identifier may export as a bare `string`: the wire schema states the D-04 grammar."""
    checked: set[tuple[str, str]] = set()
    missing: list[str] = []
    for path in sorted(schema_manifest.SCHEMA_V1_DIRECTORY.glob("*.json")):
        document: object = json.loads(path.read_text(encoding="utf-8"))
        for field_name, field_schema in _exported_id_fields(document):
            if field_name in NON_D04_ID_FIELDS:
                continue
            checked.add((path.name, field_name))
            patterns = _declared_patterns(field_schema)
            if not patterns or NO_PATTERN in patterns:
                missing.append(f"{path.name}:{field_name}")
    # Guard against a refactor that would make this test vacuous by walking nothing.
    assert {("Skill.json", "id"), ("LearningObjective.json", "target_id")} <= checked
    assert not missing, f"identifier fields exported without a D-04 pattern: {sorted(missing)}"
    assert len(checked) > len(EXPORTED_ID_PATTERNS), "the walk must see more fields than the table"


@pytest.mark.parametrize(("file_name", "field_name", "expected"), EXPORTED_ID_PATTERNS)
def test_exported_id_field_declares_its_exact_d04_pattern(
    file_name: str, field_name: str, expected: tuple[str, ...]
) -> None:
    """The committed pattern is the D-04 regex verbatim, not a prefix or a looser variant."""
    assert _declared_patterns(_committed_property(file_name, field_name)) == expected
