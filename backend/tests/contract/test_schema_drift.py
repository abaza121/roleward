"""Schema drift gate and the v1/v2 compatibility receipt for the committed JSON Schema sets.

Five properties live here because they share the manifest:

1. A fresh in-memory export matches every committed `schema/v1/*.json` and `schema/v2/*.json` file
   byte-for-byte, after applying the same CRLF-to-LF translation Git performs for a Windows
   `core.autocrlf=true` checkout. The write tests prove the exporter emits identical canonical bytes
   on every run, so the committed files are reproducible without rewriting an unchanged file.
2. The manifest and both schema directories agree in both directions: nothing exported is missing
   and no stale file is left behind, and every entry records its version and SHA-256.
3. Every live enum in `enums.py` is a closed `StrEnum` and is exported with exactly its member
   values; the one frozen enum grammar, v1's `ErrorCode`, is pinned separately to the fourteen
   values it published.
4. Version 1 is frozen: the committed set still has its recorded digest, and no v1 identifier
   grammar admits the v2 `claim:` prefix.
5. Version 2 is additive: `schema/v2/CompetencyClaim.json` declares draft 2020-12, constrains
   `schema_version` to 2, exports the `claim:<uuid7>` pattern on `id` and keeps the closed field
   set; CP9's `schema/v2/ErrorCodeV2.json` publishes the live sixteen-value error vocabulary beside
   the frozen fourteen-value v1 file.

## Compatibility rule

This is the rule ADR-004 and ADR-005 record after the F-03 amendment, stated here where the drift
gate also carries the evidence that publishing v2 changed no committed v1 byte:

- v1 documents keep decoding: `CONTRACT_SCHEMA_VERSION` stays 1, every v1 schema keeps its name,
  grammar and bytes, and no v1 file is regenerated to admit a v2 variant.
- v2 consumers opt in by name: a caller asks for `ClaimId` or `CompetencyClaim` explicitly, and the
  v1 `PersistedId` still refuses a claim identifier, so there is no permissive fallback.
- `CONTRACT_SCHEMA_VERSION` remains 1 for the v1 set, because the claim event added history beside
  the shared version rather than moving it.
- A v2 schema is never substituted for a v1 name: `schema/v2/` adds files, and the two sets share no
  file name, so a consumer that names a v1 contract cannot receive a v2 document. The error
  vocabulary is the one contract with a file in each version, and it obeys the rule by spelling:
  v1's `ErrorCode.json` is the frozen grammar and v2's live vocabulary is `ErrorCodeV2.json`.

Adding an enum member or changing a model without regenerating the schemas makes the byte-for-byte
test fail, and the message names the version and file to regenerate.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import re
from enum import StrEnum
from pathlib import Path
from typing import Final, cast

import pytest
from pydantic import ValidationError

from roleward.engine.contracts import claim, enums, ids, schema_manifest
from roleward.engine.contracts.base import CONTRACT_SCHEMA_VERSION
from roleward.engine.contracts.profile import Experience

#: Freshly rendered schema text for every exported contract, keyed by version label then file name.
FRESH_SCHEMAS: dict[str, dict[str, str]] = {
    schema_set.label: schema_manifest.render_schema_set(schema_set)
    for schema_set in schema_manifest.SCHEMA_SETS
}

#: Instruction printed in a drift failure so the fix is obvious.
_REGENERATE_HINT = "run `uv run python -m roleward.dev export-schemas` and commit the result"

#: SHA-256 over the 48 committed `schema/v1/*.json` file names and LF-normalised bytes. I1.10
#: recorded it when it published v2, and the reviewed S1 work merged from main revised it once
#: because an approved main commit added journey and planning fields to five v1 schemas. ADR-017
#: decision 3 revised it a second time: the evidence record gained `demonstration_tier`, which is
#: one field in its own document and no other v1 byte. Publishing an additive contract must not
#: change one v1 byte, so this value changes only with a recorded contract-version decision, never
#: to make a regenerated v1 file pass.
V1_COMMITTED_DIGEST: Final[str] = "5d6a6fcb78308b80393bfd5062a95226114a8e7eaeac96c7d7964717d0766b00"

#: A v2-only claim identifier the frozen v1 grammar must keep refusing.
CLAIM_INSTANCE_ID: Final[str] = "claim:0190f3a0-0000-7000-8000-0000000000c1"

#: A v1 instance identifier the same fields must keep accepting, so the rejection is not vacuous.
V1_EXPERIENCE_ID: Final[str] = "experience:0190f3a0-0000-7000-8000-0000000000c2"

#: A v1 source identifier, needed only to build a valid v1 `Experience` document.
V1_SOURCE_ID: Final[str] = "source:0190f3a0-0000-7000-8000-0000000000c3"


def _lf_bytes(path: Path) -> bytes:
    """Return a committed file's bytes with a Windows CRLF checkout normalised to LF.

    Args:
        path: Committed schema file.

    Returns:
        The file bytes with every `\\r\\n` replaced by `\\n`, which is the form `.gitattributes`
        records for `*.json`, so a checkout's line-ending policy is never reported as drift.
    """
    return path.read_bytes().replace(b"\r\n", b"\n")


def _committed_digest(schema_set: schema_manifest.SchemaSet) -> str:
    """Return the SHA-256 over one committed schema directory's file names and bytes.

    Args:
        schema_set: Version whose committed directory is hashed.

    Returns:
        Lowercase digest over `name\\0bytes\\0` for every committed `*.json` file in file-name
        order, so a renamed file, an added file and a changed byte each change the value.
    """
    digest = hashlib.sha256()
    for path in sorted(schema_set.directory.glob("*.json")):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(_lf_bytes(path))
        digest.update(b"\0")
    return digest.hexdigest()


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


def _committed_schema(schema_set: schema_manifest.SchemaSet, file_name: str) -> dict[str, object]:
    """Parse one committed schema document of one version.

    Args:
        schema_set: Version whose committed directory is read.
        file_name: File name inside that directory, for example `CompetencyClaim.json`.

    Returns:
        The parsed JSON object.

    Raises:
        AssertionError: If the file is missing or is not a JSON object.
    """
    path = schema_set.directory / file_name
    assert path.is_file(), f"{file_name} is missing from {schema_set.label}; {_REGENERATE_HINT}"
    document = _json_object(json.loads(_lf_bytes(path).decode("utf-8")))
    assert document is not None, f"{file_name} is not a JSON object"
    return document


def _property_schema(document: dict[str, object], field_name: str) -> dict[str, object]:
    """Return one top-level property's exported schema.

    Args:
        document: Parsed committed schema document.
        field_name: Property name expected in the document.

    Returns:
        The property's exported schema.

    Raises:
        AssertionError: If the document declares no properties or does not carry the field.
    """
    properties = _json_object(document.get("properties"))
    assert properties is not None, "the committed schema declares no properties"
    field_schema = _json_object(properties.get(field_name))
    assert field_schema is not None, f"the committed schema does not export {field_name}"
    return field_schema


def _declared_patterns(node: object) -> tuple[str, ...]:
    """Return every `pattern` a schema node declares, descending into its union branches.

    Args:
        node: Exported property schema, possibly an `anyOf`/`oneOf`/`allOf` union.

    Returns:
        One pattern per branch that declares one, in document order; empty when the node states no
        pattern at all.
    """
    schema = _json_object(node)
    if schema is None:
        return ()
    patterns: list[str] = []
    for keyword in ("anyOf", "oneOf", "allOf"):
        alternatives = schema.get(keyword)
        if isinstance(alternatives, list):
            for alternative in cast("list[object]", alternatives):
                patterns.extend(_declared_patterns(alternative))
    pattern = schema.get("pattern")
    if isinstance(pattern, str):
        patterns.append(pattern)
    return tuple(patterns)


def _identifier_patterns(node: object) -> tuple[str, ...]:
    """Return every pattern an identifier property declares anywhere in one schema document.

    Args:
        node: Parsed JSON value, usually a whole schema document.

    Returns:
        Patterns of properties named `id` or ending in `_id`, descending into nested objects,
        arrays, `$defs` entries and union branches. Other patterns, such as a `\\\\S` text check,
        are excluded because they state a content rule rather than an identifier grammar.
    """
    if isinstance(node, list):
        return tuple(
            pattern for item in cast("list[object]", node) for pattern in _identifier_patterns(item)
        )
    schema = _json_object(node)
    if schema is None:
        return ()
    patterns: list[str] = []
    properties = _json_object(schema.get("properties"))
    if properties is not None:
        for field_name, field_schema in properties.items():
            if field_name == "id" or field_name.endswith("_id"):
                patterns.extend(_declared_patterns(field_schema))
            patterns.extend(_identifier_patterns(field_schema))
    for keyword, value in schema.items():
        if keyword != "properties":
            patterns.extend(_identifier_patterns(value))
    return tuple(patterns)


def _accepts(property_schema: object, value: str) -> bool:
    """Report whether one exported property's patterns accept an identifier value.

    Args:
        property_schema: Exported property schema.
        value: Candidate identifier.

    Returns:
        True when one declared pattern matches the value, using JSON Schema's own `pattern`
        semantics (a search, not a full match).

    Raises:
        AssertionError: If the property declares no pattern, because the grammar assertion would
            otherwise pass without testing anything.
    """
    patterns = _declared_patterns(property_schema)
    assert patterns, "the exported property declares no pattern to test the grammar against"
    return any(re.search(pattern, value) for pattern in patterns)


def test_fresh_export_matches_every_committed_file_byte_for_byte() -> None:
    """Each committed schema directory equals a fresh export; a difference means stale schemas."""
    for schema_set in schema_manifest.SCHEMA_SETS:
        for name, content in FRESH_SCHEMAS[schema_set.label].items():
            path = schema_set.directory / name
            assert path.is_file(), f"{schema_set.label}/{name} is missing; {_REGENERATE_HINT}"
            assert _lf_bytes(path) == content.encode("utf-8"), (
                f"{schema_set.label}/{name} is stale; {_REGENERATE_HINT}"
            )


def test_export_writes_identical_bytes_on_every_run(tmp_path: Path) -> None:
    """Writing either version twice produces the same bytes and rewrites nothing the second time."""
    for schema_set in schema_manifest.SCHEMA_SETS:
        directory = tmp_path / schema_set.label
        fresh = FRESH_SCHEMAS[schema_set.label]

        first = schema_manifest.write_schema_set(schema_set, directory)
        assert first.written == tuple(fresh)
        assert first.unchanged == ()
        assert first.removed == ()
        first_bytes = {path.name: path.read_bytes() for path in directory.glob("*.json")}
        assert first_bytes == {name: content.encode("utf-8") for name, content in fresh.items()}

        second = schema_manifest.write_schema_set(schema_set, directory)
        assert second.written == ()
        assert second.removed == ()
        assert second.unchanged == tuple(fresh)
        assert {path.name: path.read_bytes() for path in directory.glob("*.json")} == first_bytes


def test_export_removes_a_schema_file_the_manifest_no_longer_lists(tmp_path: Path) -> None:
    """An obsolete committed file is deleted so a directory and its manifest cannot diverge."""
    # A directory the writer produced is complete only for the live contracts: a frozen document is
    # never written, so this one is seeded the way a checkout holds it.
    for frozen_document in schema_manifest.SCHEMA_V1_SET.exports:
        if isinstance(frozen_document, schema_manifest.FrozenSchemaDocument):
            committed = schema_manifest.SCHEMA_V1_SET.directory / schema_manifest.export_name(
                frozen_document
            )
            (tmp_path / committed.name).write_bytes(committed.read_bytes())
    obsolete = tmp_path / "RemovedModel.json"
    obsolete.write_bytes(b"{}\n")
    summary = schema_manifest.write_schema_set(schema_manifest.SCHEMA_V1_SET, tmp_path)
    assert summary.removed == ("RemovedModel.json",)
    assert not obsolete.exists()
    assert schema_manifest.schema_drift(schema_manifest.SCHEMA_V1_SET, tmp_path) == ()


def test_manifest_and_each_schema_directory_agree_in_both_directions() -> None:
    """The manifest lists exactly the committed files of every version, with no extras."""
    for schema_set in schema_manifest.SCHEMA_SETS:
        expected = {schema_manifest.export_name(target) for target in schema_set.exports}
        committed = {path.name for path in schema_set.directory.glob("*.json")}
        assert expected - committed == set(), f"missing from {schema_set.label}; {_REGENERATE_HINT}"
        assert committed - expected == set(), (
            f"present in {schema_set.label} but not the manifest; {_REGENERATE_HINT}"
        )


def test_manifest_records_the_version_and_hash_of_every_committed_schema() -> None:
    """Each entry states its wire version and the SHA-256 of the bytes actually committed."""
    sets = {schema_set.label: schema_set for schema_set in schema_manifest.SCHEMA_SETS}
    entries = schema_manifest.manifest_entries()

    expected_names = {
        f"{schema_set.label}/{schema_manifest.export_name(target)}"
        for schema_set in schema_manifest.SCHEMA_SETS
        for target in schema_set.exports
    }
    assert {entry.qualified_name for entry in entries} == expected_names
    for entry in entries:
        schema_set = sets[f"v{entry.version}"]
        committed = _lf_bytes(schema_set.directory / entry.name)
        assert entry.sha256 == hashlib.sha256(committed).hexdigest(), (
            f"{entry.qualified_name} does not record the committed bytes; {_REGENERATE_HINT}"
        )


def test_the_manifest_version_matches_the_contract_that_declares_it() -> None:
    """The receipt: v1 keeps `CONTRACT_SCHEMA_VERSION`; v2 is the claim event and shares no name."""
    assert CONTRACT_SCHEMA_VERSION == 1
    assert schema_manifest.SCHEMA_V1_SET.version == CONTRACT_SCHEMA_VERSION
    assert schema_manifest.SCHEMA_V2_SET.version == claim.CLAIM_SCHEMA_VERSION == 2

    v1_names = {
        schema_manifest.export_name(target) for target in schema_manifest.SCHEMA_V1_SET.exports
    }
    v2_names = {
        schema_manifest.export_name(target) for target in schema_manifest.SCHEMA_V2_SET.exports
    }
    assert v1_names & v2_names == set(), "a v2 schema may never be substituted for a v1 name"


def test_committed_v1_schema_bytes_are_the_recorded_frozen_set() -> None:
    """Publishing v2 changed no v1 byte: the committed v1 set still has its recorded digest."""
    assert _committed_digest(schema_manifest.SCHEMA_V1_SET) == V1_COMMITTED_DIGEST, (
        "a committed schema/v1 file changed; v1 is frozen, so a new contract belongs in schema/v2"
    )


def test_v1_relation_endpoints_still_reject_a_v2_claim_identifier() -> None:
    """The committed v1 instance grammar admits no `claim:` endpoint, and still admits v1 IDs."""
    document = _committed_schema(schema_manifest.SCHEMA_V1_SET, "Relation.json")
    endpoints = _property_schema(document, "from_id")

    assert _accepts(endpoints, V1_EXPERIENCE_ID), (
        "the v1 union must keep accepting a v1 instance ID"
    )
    assert not _accepts(endpoints, CLAIM_INSTANCE_ID), (
        "a v2 claim identifier must not validate against the frozen v1 instance grammar"
    )


def test_no_committed_v1_identifier_schema_admits_a_v2_claim_identifier() -> None:
    """Every v1 identifier pattern refuses `claim:`: publishing v2 widened no v1 contract."""
    checked = 0
    for path in sorted(schema_manifest.SCHEMA_V1_DIRECTORY.glob("*.json")):
        document: object = json.loads(_lf_bytes(path).decode("utf-8"))
        for pattern in _identifier_patterns(document):
            checked += 1
            assert re.search(pattern, CLAIM_INSTANCE_ID) is None, (
                f"{path.name} admits a v2 claim identifier through {pattern!r}"
            )
    assert checked > 0, "the v1 set exports no identifier pattern, so the check would be vacuous"


def test_v1_models_still_reject_a_v2_claim_identifier() -> None:
    """A v2 `claim:` id fails the v1 contracts, proving the v1 field grammar did not widen."""
    with pytest.raises(ValidationError) as raised:
        Experience(
            id=CLAIM_INSTANCE_ID,
            context="synthetic context",
            claimed_responsibility="synthetic responsibility",
            source_ids=(V1_SOURCE_ID,),
        )
    assert raised.value.errors()[0]["loc"] == ("id",)


def test_v2_claim_schema_publishes_the_versioned_grammar() -> None:
    """The v2 claim schema carries draft 2020-12, version 2, the claim pattern and a closed set."""
    document = _committed_schema(schema_manifest.SCHEMA_V2_SET, "CompetencyClaim.json")
    assert document.get("$schema") == schema_manifest.JSON_SCHEMA_DIALECT
    assert document.get("additionalProperties") is False

    version = _property_schema(document, "schema_version")
    assert version.get("const") == claim.CLAIM_SCHEMA_VERSION == 2

    identifier = _property_schema(document, "id")
    assert identifier.get("pattern") == ids.CLAIM_ID_PATTERN
    assert _accepts(identifier, CLAIM_INSTANCE_ID)

    properties = _json_object(document.get("properties"))
    assert properties is not None, "the v2 claim schema declares no properties"
    assert set(properties) == {
        "asserted_at",
        "asserted_level",
        "basis",
        "id",
        "objective_id",
        "schema_version",
        "scope",
        "skill_id",
        "source_ids",
    }
    assert document.get("required") == [
        "id",
        "skill_id",
        "scope",
        "asserted_level",
        "basis",
        "asserted_at",
    ]


def test_the_v2_manifest_publishes_the_live_error_vocabulary_beside_the_frozen_v1_file() -> None:
    """CP9's two codes are v2 only: v1 lists fourteen values and v2 lists all sixteen."""
    v1 = _committed_schema(schema_manifest.SCHEMA_V1_SET, "ErrorCode.json")
    assert v1.get("title") == "ErrorCode"
    assert v1.get("enum") == list(enums.V1_ERROR_CODES)
    assert "PAYLOAD_TOO_LARGE" not in cast("list[object]", v1.get("enum"))

    v2 = _committed_schema(schema_manifest.SCHEMA_V2_SET, "ErrorCodeV2.json")
    assert v2.get("$schema") == schema_manifest.JSON_SCHEMA_DIALECT
    assert v2.get("title") == "ErrorCode"
    assert v2.get("enum") == [code.value for code in enums.ErrorCode]
    assert {"PAYLOAD_TOO_LARGE", "UNSUPPORTED_MEDIA_TYPE"} <= set(
        cast("list[object]", v2.get("enum"))
    )
    assert schema_manifest.export_name(enums.ErrorCode) == "ErrorCodeV2.json"


def test_a_missing_v2_entry_is_reported_by_the_drift_check(tmp_path: Path) -> None:
    """An absent v2 directory fails `--check` instead of passing because v1 alone is clean."""
    assert schema_manifest.schema_drift(schema_manifest.SCHEMA_V2_SET, tmp_path) == (
        "missing v2/CompetencyClaim.json",
        "missing v2/ErrorCodeV2.json",
        "missing v2/GapAnalysis.json",
        "missing v2/RelationV2.json",
    )
    assert schema_manifest.schema_sets_drift() == ()


def test_every_live_enum_is_closed_and_exported_with_exactly_its_members() -> None:
    """Each live `enums.py` vocabulary is exported as a closed string enum with no extra values."""
    # The frozen v1 `ErrorCode` grammar is a pinned value list, not a class, so only class targets
    # are live enums; the frozen one is checked by its own test below. A set may also publish a
    # vocabulary a later module declares — the I5 sets do — and those are checked by the set that
    # owns them, so this test stays scoped to the vocabularies this module defines.
    exported_enums = {
        target.__name__: target
        for schema_set in schema_manifest.SCHEMA_SETS
        for target in schema_set.exports
        if isinstance(target, type)
        and issubclass(target, StrEnum)
        and target.__module__ == enums.__name__
    }
    discovered_enums = {
        name: member
        for name, member in inspect.getmembers(enums, inspect.isclass)
        if member.__module__ == enums.__name__
    }

    assert discovered_enums, "the contract enums module defines at least one vocabulary"
    assert set(discovered_enums) == set(exported_enums), (
        "every live enum in enums.py must be listed in one schema set"
    )

    for name, enum_type in discovered_enums.items():
        assert issubclass(enum_type, StrEnum), f"{name} must be a StrEnum"
        members = list(enum_type)
        assert len(members) == len(enum_type.__members__), f"{name} declares aliases"
        assert len({member.value for member in members}) == len(members), f"{name} repeats values"

        expected_document = {
            "$schema": schema_manifest.JSON_SCHEMA_DIALECT,
            "enum": [member.value for member in members],
            "title": name,
            "type": "string",
        }
        expected_text = (
            json.dumps(
                expected_document,
                sort_keys=True,
                indent=2,
                ensure_ascii=False,
            )
            + "\n"
        )
        assert schema_manifest.render_schema(enum_type) == expected_text, (
            f"{name}.json must export exactly the closed member list"
        )


def test_error_code_schema_exports_the_two_d06_codes() -> None:
    """The committed error vocabulary contains `NOT_FOUND` and `IDEMPOTENCY_CONFLICT`."""
    document = (schema_manifest.SCHEMA_V1_DIRECTORY / "ErrorCode.json").read_text(encoding="utf-8")
    assert '"NOT_FOUND"' in document
    assert '"IDEMPOTENCY_CONFLICT"' in document
