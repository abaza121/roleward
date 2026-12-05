"""Schema drift gate for the committed JSON Schema set.

Three properties live here because they share the manifest:

1. A fresh in-memory export matches every committed `schema/v1/*.json` file byte-for-byte, after
   applying the same CRLF-to-LF translation Git performs for a Windows `core.autocrlf=true`
   checkout. The additional write test proves the export itself emits identical canonical bytes on
   every run, so the committed files are reproducible.
2. The manifest and the `schema/v1/` directory agree in both directions: nothing exported is
   missing and no stale file is left behind.
3. Every enum in `enums.py` is a closed `StrEnum` and is exported with exactly its member values.

Adding an enum member or changing a model without regenerating the schemas makes test 1 fail; the
task report records the exact failure observed with a temporary probe member.
"""

from __future__ import annotations

import inspect
import json
from enum import StrEnum
from pathlib import Path

from roleward.engine.contracts import enums, schema_manifest

#: Freshly rendered schema text for every exported contract, keyed by committed file name.
FRESH_SCHEMAS: dict[str, str] = schema_manifest.render_schema_set()

#: Instruction printed in a drift failure so the fix is obvious.
_REGENERATE_HINT = "run `uv run python -m roleward.dev export-schemas` and commit the result"


def test_fresh_export_matches_every_committed_file_byte_for_byte() -> None:
    """Every committed schema file equals a fresh export; a difference means stale schemas."""
    for name, content in FRESH_SCHEMAS.items():
        path = schema_manifest.SCHEMA_V1_DIRECTORY / name
        assert path.is_file(), f"{name} is missing from schema/v1; {_REGENERATE_HINT}"
        # Git may materialise CRLF on a Windows checkout; normalise that one difference away so a
        # stale schema is still caught while a checkout's line-ending policy is not a false alarm.
        committed = path.read_bytes().replace(b"\r\n", b"\n")
        assert committed == content.encode("utf-8"), f"{name} is stale; {_REGENERATE_HINT}"


def test_export_writes_identical_bytes_on_every_run(tmp_path: Path) -> None:
    """Writing the full set twice produces the same bytes and rewrites nothing the second time."""
    first = schema_manifest.write_schema_set(tmp_path)
    assert first.written == tuple(FRESH_SCHEMAS)
    assert first.unchanged == ()
    assert first.removed == ()

    first_bytes = {path.name: path.read_bytes() for path in tmp_path.glob("*.json")}
    assert first_bytes == {name: content.encode("utf-8") for name, content in FRESH_SCHEMAS.items()}

    second = schema_manifest.write_schema_set(tmp_path)
    assert second.written == ()
    assert second.removed == ()
    assert second.unchanged == tuple(FRESH_SCHEMAS)
    assert {path.name: path.read_bytes() for path in tmp_path.glob("*.json")} == first_bytes


def test_export_removes_a_schema_file_the_manifest_no_longer_lists(tmp_path: Path) -> None:
    """An obsolete committed file is deleted so the directory and manifest cannot diverge."""
    obsolete = tmp_path / "RemovedModel.json"
    obsolete.write_bytes(b"{}\n")
    summary = schema_manifest.write_schema_set(tmp_path)
    assert summary.removed == ("RemovedModel.json",)
    assert not obsolete.exists()
    assert schema_manifest.schema_drift(tmp_path) == ()


def test_manifest_and_schema_directory_agree_in_both_directions() -> None:
    """The manifest lists exactly the files present in `schema/v1/`, with no extras either way."""
    expected = {schema_manifest.export_name(target) for target in schema_manifest.SCHEMA_EXPORTS}
    committed = {path.name for path in schema_manifest.SCHEMA_V1_DIRECTORY.glob("*.json")}
    assert expected - committed == set(), f"missing from schema/v1; {_REGENERATE_HINT}"
    assert committed - expected == set(), (
        f"present in schema/v1 but not the manifest; {_REGENERATE_HINT}"
    )


def test_every_enum_is_closed_and_exported_with_exactly_its_members() -> None:
    """Each `enums.py` vocabulary is exported as a closed string enum with no extra values."""
    exported_enums = {
        target.__name__: target
        for target in schema_manifest.SCHEMA_EXPORTS
        if issubclass(target, StrEnum)
    }
    discovered_enums = {
        name: member
        for name, member in inspect.getmembers(enums, inspect.isclass)
        if member.__module__ == enums.__name__
    }

    assert discovered_enums, "the contract enums module defines at least one vocabulary"
    assert set(discovered_enums) == set(exported_enums), (
        "every enum in enums.py must be listed in SCHEMA_EXPORTS"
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
