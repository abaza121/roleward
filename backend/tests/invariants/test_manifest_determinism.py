"""Determinism evidence for the frozen `backend-01` source pack and citation manifest.

E2 (plan sections 10.1 and 12, requirement LK-13 structural) makes one source pack hashable: the
scenario's `pack.json` is the canonical serialisation of an E1 `LessonSourcePack`, `citations.json`
holds the snapshot, passages and citation a committed citation resolves against, and the hash of
either is the repository's one canonical JSON encoding (C2's `canonical_json_bytes`) with no
timestamp, no absolute path and no dependence on how the content was ordered.

Every test below names the variation it rules out, because a determinism claim is only meaningful
against a stated source of variation:

* another process, with a different hash seed, computing the hash;
* the same content rebuilt with every mapping's keys in the opposite order;
* a citation collection delivered in another order;
* one changed byte in a copied pack;
* offsets that were typed in rather than sliced out of the stored file.

The module is read-only against the repository: the byte-change probe copies the scenario into
`tmp_path` and mutates the copy, and the subprocess only reports. The annotation is read for one
comparison only — proving that D2's reviewer record and the typed citation manifest state the same
offsets — never as an input to a hash.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Final, cast

from roleward.dev import cli, fixtures, packs
from roleward.dev.fixtures import load_scenario
from roleward.engine.contracts.notebook import (
    Citation,
    LessonSourcePack,
    LessonSourcePackStatus,
    validate_pack_citations,
)
from roleward.engine.contracts.sources import normalise_source_text

#: The frozen scenario this module proves; its directory name is its identity.
SCENARIO_ID: Final[str] = "backend-01"

#: Source note carrying both permitted passages.
SOURCE_NAME: Final[str] = "request-idempotency"

#: The one snapshot both passages belong to, and the two passage identifiers the pack names.
SNAPSHOT_ID: Final[str] = "source:01a24276-7600-71e9-a083-f933fd592533"
SELECTED_SPAN_ID: Final[str] = "span:01a24276-7600-71e9-a083-f932b7e2d623"
CONFLICTING_SPAN_ID: Final[str] = "span:01a24276-7600-71e9-a083-f9600d24b1e2"

#: The conflicting passage's recorded offset, locator and exact excerpt.
#:
#: It is the withdrawn revision's fixed retention window. The excerpt spans two line breaks and one
#: non-ASCII code point — an em dash — so the round-trip below fails for a byte offset, a UTF-16
#: offset or a re-typed passage rather than only for an off-by-one.
CONFLICTING_PASSAGE: Final[dict[str, object]] = {
    "end": 2154,
    "excerpt": (
        "An earlier revision of this note, since withdrawn, fixed the retention\n"
        "window at a flat 24 hours \u2014 a stored key older than that was discarded, and a "
        "request that arrived\nafter it was handled as a new intent."
    ),
    "locator": "Section 6, Superseded revision, kept for the conflict case",
    "start": 1947,
}

#: The repository's `backend/` directory, the working directory a developer runs `uv` in.
BACKEND_DIRECTORY: Final[Path] = Path(__file__).resolve().parents[2]

#: The scenario directory inside this checkout.
SCENARIO_DIRECTORY: Final[Path] = (
    fixtures.DEFAULT_EVALUATIONS_ROOT / fixtures.SCENARIOS_DIRECTORY / SCENARIO_ID
)

#: D2's reviewer annotations for this scenario; read here, never written.
ANNOTATIONS: Final[Path] = (
    fixtures.DEFAULT_EVALUATIONS_ROOT / fixtures.ANNOTATIONS_DIRECTORY / SCENARIO_ID
)


def _json_object(path: Path) -> dict[str, object]:
    """Read one JSON fixture as a string-keyed mapping.

    Args:
        path: File to read; the bytes are decoded as UTF-8 with no newline translation.

    Returns:
        The parsed object. Its values stay `object` until a contract narrows them, so the test never
        trusts a shape the fixture merely happens to have.

    Raises:
        AssertionError: If the file is not a JSON object.
    """
    loaded: object = json.loads(path.read_bytes())
    assert isinstance(loaded, dict), f"{path.name} is not a JSON object"
    return cast("dict[str, object]", loaded)


def _json_array(value: object) -> list[object]:
    """Narrow one parsed JSON value to an array.

    Args:
        value: Parsed JSON value of unknown shape.

    Returns:
        The elements of the array.

    Raises:
        AssertionError: If the value is not a JSON array.
    """
    assert isinstance(value, list), "expected a JSON array"
    return cast("list[object]", value)


def _reverse_entries(value: object) -> object:
    """Rebuild a JSON value with every object's keys in the opposite order.

    Args:
        value: JSON-shaped value: objects, arrays and scalars.

    Returns:
        The same content with every mapping's insertion order reversed and every array's order kept.
        Two mappings with different insertion orders compare equal, so a caller has to inspect the
        key sequence to prove the rebuild actually reordered anything.
    """
    if isinstance(value, dict):
        mapping = cast("dict[str, object]", value)
        return {key: _reverse_entries(mapping[key]) for key in reversed(list(mapping))}
    if isinstance(value, list):
        return [_reverse_entries(item) for item in cast("list[object]", value)]
    return value


def _hash_pack_summary(hash_seed: str) -> dict[str, object]:
    """Run `python -m roleward.dev hash-pack` in a fresh process and return its summary.

    Args:
        hash_seed: `PYTHONHASHSEED` the child process runs with. Two different seeds are what turn
            "another process" into "another process whose hash-randomised iteration order differs".

    Returns:
        The parsed JSON summary line; the command prints exactly one line and nothing else.

    Raises:
        AssertionError: If the command exits non-zero, prints more than one line or prints something
            that is not a JSON object.
    """
    environment = os.environ.copy()
    environment["PYTHONHASHSEED"] = hash_seed
    completed = subprocess.run(
        [sys.executable, "-m", "roleward.dev", "hash-pack", "--scenario", SCENARIO_ID],
        capture_output=True,
        check=False,
        cwd=BACKEND_DIRECTORY,
        env=environment,
        text=True,
        timeout=300,
    )
    assert completed.returncode == 0, completed.stderr
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    assert len(lines) == 1, completed.stdout
    summary: object = json.loads(lines[0])
    assert isinstance(summary, dict), completed.stdout
    return cast("dict[str, object]", summary)


def test_two_processes_compute_the_same_pack_hash() -> None:
    """Two interpreter processes with different hash seeds must agree on the pack hash.

    Rules out a hash that depends on process state, on the interpreter's hash-randomised iteration
    order or on which process ran first: two children start from the same frozen files and must
    report the same sixty-four hexadecimal characters, and the parent must agree with both.
    """
    first = _hash_pack_summary("1")
    second = _hash_pack_summary("4294967295")

    assert first["status"] == "clean", first["problems"]
    assert second["status"] == "clean", second["problems"]
    assert first["problems"] == []
    assert second["problems"] == []
    assert first["command"] == "hash-pack"
    assert first["pack"] == packs.hash_pack(SCENARIO_ID).pack_id
    assert first["hash"] == second["hash"], (first["hash"], second["hash"])
    assert first["hash"] == packs.hash_pack(SCENARIO_ID).hash

    hash_text = first["hash"]
    assert isinstance(hash_text, str)
    assert len(hash_text) == 64
    assert set(hash_text) <= set("0123456789abcdef")


def test_reversing_the_entry_order_does_not_change_the_pack_hash() -> None:
    """The same pack content with reversed mapping keys must hash identically.

    Rules out a hash computed from a mapping's iteration order: the stored `pack.json` writes its
    keys sorted, and any reader that rebuilt the document in another order — a decoded payload, a
    diff tool, a second writer — must produce the same bytes and therefore the same hash.
    """
    document = _json_object(SCENARIO_DIRECTORY / packs.PACK_FILENAME)
    rebuilt = _reverse_entries(document)
    assert isinstance(rebuilt, dict)
    reversed_document = cast("dict[str, object]", rebuilt)

    assert list(reversed_document) == list(reversed(list(document))), "keys must be reordered"
    assert list(document) != list(reversed_document)

    assert packs.pack_canonical_bytes(document) == packs.pack_canonical_bytes(reversed_document)
    assert packs.pack_hash(document) == packs.pack_hash(reversed_document)
    assert packs.pack_hash(document) == packs.hash_pack(SCENARIO_ID).hash


def test_reversing_the_citation_set_does_not_change_its_hash() -> None:
    """Citations delivered in another order, and with reversed keys, must hash identically.

    Rules out a citation-manifest hash that depends on collection order. The manifest is a set of
    records identified by the pack version, snapshot, span and claim offsets they name, so the order
    they were collected in is not content; only a change to a record changes the hash.
    """
    document = _json_object(SCENARIO_DIRECTORY / packs.CITATION_FILENAME)
    committed = _json_array(document["citations"])
    assert len(committed) == 1
    first = Citation.model_validate(committed[0])
    # A second record differing only in its claim span: a one-entry manifest cannot prove order
    # independence, and two identical records would not distinguish a sort from a shuffle.
    second = first.model_copy(update={"claim_end": first.claim_end - 1})
    first_payload = first.model_dump(mode="json")
    second_payload = second.model_dump(mode="json")
    document["citations"] = [first_payload, second_payload]
    reordered = dict(document, citations=[second_payload, first_payload])

    assert packs.citation_manifest_hash(document) == packs.citation_manifest_hash(reordered)
    assert packs.citation_manifest_bytes(document) == packs.citation_manifest_bytes(reordered)
    reversed_keys = _reverse_entries(document)
    assert packs.citation_manifest_hash(document) == packs.citation_manifest_hash(reversed_keys)

    assert packs.citation_manifest_hash(document) != packs.citation_manifest_hash(
        dict(document, citations=[first_payload])
    )


def test_flipping_one_byte_changes_the_pack_hash(tmp_path: Path) -> None:
    """One changed byte in a copied `pack.json` must change the hash and fail the command.

    Rules out a hash that ignores content and a drift check that cannot fail: the copy's pack is
    mutated in place without touching the repository, the recomputed hash differs, the stored
    manifest still names the old digest, and `hash-pack` exits non-zero for the copy.
    """
    original = packs.hash_pack(SCENARIO_ID)
    assert original.problems == ()
    root = tmp_path / "evaluations"
    copy = root / fixtures.SCENARIOS_DIRECTORY / SCENARIO_ID
    copy.parent.mkdir(parents=True)
    shutil.copytree(SCENARIO_DIRECTORY, copy)

    pack_path = copy / packs.PACK_FILENAME
    stored = pack_path.read_bytes()
    marker = b'"explanation":"'
    offset = stored.index(marker) + len(marker)
    replacement = b"Z" if stored[offset : offset + 1] != b"Z" else b"Y"
    mutated = stored[:offset] + replacement + stored[offset + 1 :]
    assert mutated != stored
    assert len(mutated) == len(stored)
    pack_path.write_bytes(mutated)

    changed = packs.hash_pack(SCENARIO_ID, evaluations_root=root)
    assert changed.hash != original.hash
    assert changed.stored_sha256 != original.stored_sha256
    assert changed.status == "drift"
    assert len(changed.problems) == 1, changed.problems
    assert "records sha256" in changed.problems[0]
    assert original.stored_sha256 in changed.problems[0]

    # The repository's pack is unchanged by the probe, and the command reports the copy as drift.
    assert packs.hash_pack(SCENARIO_ID).hash == original.hash
    exit_code = cli.main(["hash-pack", "--scenario", SCENARIO_ID, "--evaluations-root", str(root)])
    assert exit_code == cli.EXIT_STALE


def test_passage_offsets_round_trip_to_the_stored_text() -> None:
    """Every recorded offset must slice its excerpt exactly out of the stored source text.

    Rules out byte offsets, UTF-16 offsets, a passage typed in by hand and a snapshot that hashes
    another file's bytes: each passage is checked against the verified text the loader read, and the
    passage D2's review record does not list is pinned here as the scenario's second permitted
    passage.
    """
    scenario = load_scenario(SCENARIO_ID)
    source_text = normalise_source_text(scenario.sources[SOURCE_NAME])
    pack = LessonSourcePack.model_validate(scenario.pack)

    assert set(scenario.passages) == {SELECTED_SPAN_ID, CONFLICTING_SPAN_ID}
    for span_id, passage in scenario.passages.items():
        assert passage.snapshot_id == SNAPSHOT_ID
        assert source_text[passage.start : passage.end] == passage.excerpt, span_id
        # `verify_excerpt` re-derives the slice, so a passage cannot vouch for its own text.
        passage.verify_excerpt(source_text)

    conflicting = scenario.passages[CONFLICTING_SPAN_ID]
    assert conflicting.start == CONFLICTING_PASSAGE["start"]
    assert conflicting.end == CONFLICTING_PASSAGE["end"]
    assert conflicting.excerpt == CONFLICTING_PASSAGE["excerpt"]
    assert conflicting.locator == CONFLICTING_PASSAGE["locator"]
    # The excerpt holds one non-ASCII code point, so code-point and byte offsets differ here.
    assert any(ord(character) > 127 for character in conflicting.excerpt)
    assert len(conflicting.excerpt.encode("utf-8")) != len(conflicting.excerpt)

    # The selected passage and the citation are D2's review record; the typed manifest must agree
    # with it instead of becoming a second, silently diverging copy.
    evidence = _json_object(ANNOTATIONS / "expected-evidence.json")
    permitted = cast("dict[str, object]", evidence["permitted_passage"])
    recorded = cast("dict[str, object]", permitted["span"])
    selected = scenario.passages[SELECTED_SPAN_ID]
    assert recorded["start"] == selected.start
    assert recorded["end"] == selected.end
    assert recorded["excerpt"] == selected.excerpt
    assert recorded["locator"] == selected.locator

    citation = scenario.citations[0]
    assert citation.model_dump(mode="json") == _json_array(evidence["citations"])[0]
    claim = _json_array(evidence["claims"])[0]
    claim_span = cast("dict[str, object]", cast("dict[str, object]", claim)["span"])
    assert (
        citation.claim_slice(scenario.answers["independent-cross-instance"]) == claim_span["text"]
    )

    named = {passage_id for facet in pack.coverage.facets for passage_id in facet.passage_ids}
    assert {SELECTED_SPAN_ID, CONFLICTING_SPAN_ID} <= named

    snapshot = scenario.snapshots[0]
    source_bytes = (SCENARIO_DIRECTORY / "sources" / f"{SOURCE_NAME}.md").read_bytes()
    recorded_source = scenario.manifest.files[f"sources/{SOURCE_NAME}.md"]
    assert recorded_source.sha256 == hashlib.sha256(source_bytes).hexdigest()
    assert snapshot.content_hash == f"sha256:{recorded_source.sha256}"
    assert snapshot.locator.endswith(f"sources/{SOURCE_NAME}.md")


def test_the_limited_pack_names_its_unresolved_facet() -> None:
    """A `limited` pack must state the facet it could not resolve and the conflict it found.

    Rules out a pack that is limited but silent about the gap, and a conflict blended into a false
    consensus: the missing side of the objective is named in `unresolved_facets` and in the
    explanation, the retention-window facet is `conflicting` and names both passages, and the
    committed citation still validates against the pack version it names.
    """
    scenario = load_scenario(SCENARIO_ID)
    pack = LessonSourcePack.model_validate(scenario.pack)

    assert pack.status is LessonSourcePackStatus.LIMITED
    assert pack.unresolved_facets, "a limited pack must name the facet it could not resolve"
    facets = {facet.facet: facet for facet in pack.coverage.facets}
    for unresolved in pack.unresolved_facets:
        assert unresolved in facets, unresolved
        assert facets[unresolved].status.value in {"missing", "conflicting"}
    assert pack.explanation is not None
    for unresolved in pack.unresolved_facets:
        assert unresolved in pack.explanation

    retention = facets["request-key retention window"]
    assert retention.status.value == "conflicting"
    assert set(retention.passage_ids) == {SELECTED_SPAN_ID, CONFLICTING_SPAN_ID}
    assert len(pack.coverage.version_conflicts) == 2
    assert all("retention" in conflict for conflict in pack.coverage.version_conflicts)
    assert pack.coverage.unresolved_questions

    validate_pack_citations(pack, scenario.citations)
