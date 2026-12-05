"""Deterministic serialisation and hashing of a scenario's pack and citation manifests.

Plan sections 10.1 and 12 (E2) require a pack's hash to be identical across processes, platforms
and the order the content was read in, and LK-13 asks for deterministic manifests offline. This
module is that hash, and the only place it is computed.

The canonical form
------------------
The hash input is `roleward.engine.ports.store.canonical_json_bytes` over the *contract payload* of
the pack or of the citation manifest, and `payload_content_hash` over exactly those bytes: UTF-8,
object keys sorted by code point, `","`/`":"` separators, no insignificant whitespace, floats
refused. The payload is `model.model_dump(mode="json")` of the validated record, so a value
that only looks like an integer, a float where a count is meant, or a field the contract does not
define cannot reach the hash. Nothing else is added: no timestamp, no absolute path, no file length
and no platform-specific separator. This module defines no second encoder and no second digest
algorithm; it calls C2's helpers, which is the input E1's module docstring states for these two
manifests.

Two consequences are checked rather than assumed:

* A frozen JSON fixture is stored as its canonical bytes plus exactly one trailing newline — the one
  byte a text file needs and JSON does not. The digest of the stored bytes, which is what
  `manifest.json` records for `pack.json`, is therefore derived from the canonical payload rather
  than independent of it, and `hash_pack` compares the two instead of trusting either.
* A citation manifest is a *collection*: its records are identified by the pack version, snapshot,
  span and claim offsets they name, so its hash sorts them by that key. The pack is one versioned
  record whose list fields the contract fixes, so its payload keeps the order the contract states.

Order independence is a property of the encoder and not of a caller's discipline: `json.dumps`
sorts keys, so the same content parsed from differently ordered bytes produces the same canonical
bytes. What the hash rules out is therefore any dependence on dictionary insertion order, on the
order files were read, on the process that computed it and on the platform — none of which an
evidence manifest may have.

Read-only
---------
Nothing here writes, creates, renames or deletes a file. A pack hash that differs from the frozen
manifest is reported as drift and stays a reviewed decision: the reviewer recomputes the value
with `python -m roleward.dev hash-pack --scenario <id>` and records it in `manifest.json` by hand,
exactly as `check-migrations` keeps a changed revision a reviewed decision.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast

from pydantic import ValidationError

from roleward.dev.fixtures import (
    DEFAULT_EVALUATIONS_ROOT,
    MANIFEST_FILENAME,
    SCENARIOS_DIRECTORY,
    CitationManifest,
    ScenarioManifest,
)
from roleward.engine.contracts.notebook import Citation, LessonSourcePack
from roleward.engine.ports.store import (
    HASH_ALGORITHM,
    InvalidDocumentFailure,
    canonical_json_bytes,
    payload_content_hash,
)

#: The source-pack manifest inside a scenario directory.
PACK_FILENAME: Final[str] = "pack.json"

#: The citation manifest inside a scenario directory.
CITATION_FILENAME: Final[str] = "citations.json"

#: The single byte that separates a stored JSON fixture from its canonical serialisation.
#:
#: A text file ends with a newline and canonical JSON does not, so the stored form is the canonical
#: bytes plus this one byte. Keeping it a named constant is what lets the stored digest be derived
#: from the canonical payload instead of being a second, unexplained hash.
STORED_JSON_TERMINATOR: Final[bytes] = b"\n"


class PackManifestError(RuntimeError):
    """Raised when a pack or citation manifest cannot be read as the contract it claims to be.

    Every message names the scenario and the file, and none quotes fixture text or an excerpt: a
    failure is about a shape or a digest, and a source passage is content rather than an error
    detail (D-06's rule for safe messages applies to developer tooling too, so a log line can never
    carry a source passage).
    """


@dataclass(frozen=True, slots=True)
class PackHash:
    """Recomputed identity of one scenario's pack and whether the stored copies agree.

    Attributes:
        pack_id: `pack:<uuid7>` identifier the pack document carries.
        hash: Lowercase hexadecimal SHA-256 over the pack's canonical payload bytes; the value the
            determinism tests compare across processes, platforms and entry order.
        stored_sha256: Lowercase hexadecimal SHA-256 of the bytes `pack.json` must contain, which is
            the value the scenario manifest records for it.
        problems: Human-readable drift, empty when the stored file is the canonical serialisation
            and the manifest records that exact file.
    """

    pack_id: str
    hash: str
    stored_sha256: str
    problems: tuple[str, ...]

    @property
    def status(self) -> str:
        """Return `"clean"` or `"drift"` for the machine-readable summary line."""
        return "drift" if self.problems else "clean"


def pack_payload(document: object) -> dict[str, object]:
    """Validate a pack document and return the payload its hash is computed over.

    Args:
        document: Parsed JSON value of a `pack.json`. It is typed `object` because this function is
            the boundary that validates it, exactly as E1's contracts expect.

    Returns:
        `LessonSourcePack.model_dump(mode="json")`: the contract's own field set, with integers
        still integers and every optional list present as an empty list rather than absent.

    Raises:
        PackManifestError: If the document does not validate as a `LessonSourcePack`, including a
            `limited` pack with no explanation or no unresolved facet, which LKRES §4 step 8
            forbids.
    """
    try:
        pack = LessonSourcePack.model_validate(document)
    except ValidationError as error:
        raise PackManifestError(
            f"{PACK_FILENAME} does not validate as LessonSourcePack: {_summarise(error)}"
        ) from error
    # `model_dump(mode="json")` is JSON-shaped by contract; the cast narrows pydantic's `Any` here
    # so no untyped value leaves this module.
    return cast("dict[str, object]", pack.model_dump(mode="json"))


def pack_canonical_bytes(document: object) -> bytes:
    """Encode a pack document as the canonical bytes its hash covers.

    Args:
        document: Parsed JSON value of a `pack.json`.

    Returns:
        The canonical JSON bytes of the validated payload: sorted keys, no insignificant whitespace,
        UTF-8, and no trailing newline.

    Raises:
        PackManifestError: If the document is not a valid pack, or if the payload carries a value
            the canonical encoder refuses, such as a float.
    """
    return _canonical_json(PACK_FILENAME, pack_payload(document))


def pack_hash(document: object) -> str:
    """Return the deterministic SHA-256 of one pack document.

    Args:
        document: Parsed JSON value of a `pack.json`, read from the stored file or built by a test.

    Returns:
        Sixty-four lowercase hexadecimal characters over the canonical payload bytes. The value is
        the same in another process, on another platform and after the entries were read in another
        order, because the encoder sorts keys and no field of the payload is a clock or a path.

    Raises:
        PackManifestError: If the document is not a valid pack; see `pack_payload`.
    """
    return _content_hash(PACK_FILENAME, pack_payload(document))


def stored_json_digest(canonical: bytes) -> str:
    """Return the SHA-256 of a canonical serialisation as it is stored on disk.

    Args:
        canonical: Canonical JSON bytes, as `pack_canonical_bytes` returns them.

    Returns:
        The lowercase hexadecimal digest of `canonical` followed by the single
        `STORED_JSON_TERMINATOR` byte, which is the file `manifest.json` records.

    Raises:
        PackManifestError: If `canonical` already ends with a newline, because then the stored form
            would carry two and the fixture's bytes would no longer be the canonical serialisation.
    """
    if canonical.endswith(STORED_JSON_TERMINATOR):
        raise PackManifestError(
            "the canonical serialisation must not end with a newline; the stored fixture adds "
            "exactly one terminator, so a second one would put a byte in the hash that JSON does "
            "not have."
        )
    return hashlib.new(HASH_ALGORITHM, canonical + STORED_JSON_TERMINATOR).hexdigest()


def citation_manifest_payload(document: object) -> dict[str, object]:
    """Validate a citation manifest and return the payload its hash is computed over.

    Args:
        document: Parsed JSON value of a `citations.json`: `citations`, `passages` keyed by span ID,
            and `snapshots`.

    Returns:
        The three collections as E1 records, with citations and snapshots sorted by a total order
        and passages keyed by span ID. A citation manifest is a set of records whose identity is
        the pack version, snapshot, span and claim offsets they name, so the order they were
        collected in must not reach the hash.

    Raises:
        PackManifestError: If the document is not a citation manifest or one of its records fails
            its contract.
    """
    manifest = _citation_manifest(document)
    return {
        "citations": [
            citation.model_dump(mode="json")
            for citation in sorted(manifest.citations, key=_citation_order_key)
        ],
        "passages": {
            span_id: manifest.passages[span_id].model_dump(mode="json")
            for span_id in sorted(manifest.passages)
        },
        "snapshots": [
            snapshot.model_dump(mode="json")
            for snapshot in sorted(manifest.snapshots, key=lambda entry: entry.id)
        ],
    }


def citation_manifest_bytes(document: object) -> bytes:
    """Encode a citation manifest as the canonical bytes its hash covers.

    Args:
        document: Parsed JSON value of a `citations.json`.

    Returns:
        The canonical JSON bytes of the sorted payload, with no trailing newline.

    Raises:
        PackManifestError: If the document is not a citation manifest, or a record carries a value
            the canonical encoder refuses.
    """
    return _canonical_json(CITATION_FILENAME, citation_manifest_payload(document))


def citation_manifest_hash(document: object) -> str:
    """Return the deterministic SHA-256 of one citation manifest.

    Args:
        document: Parsed JSON value of a `citations.json`.

    Returns:
        Sixty-four lowercase hexadecimal characters over the canonical payload bytes.

    Raises:
        PackManifestError: If the document is not a citation manifest; see
            `citation_manifest_payload`.
    """
    return _content_hash(CITATION_FILENAME, citation_manifest_payload(document))


def hash_pack(scenario_id: str, *, evaluations_root: Path | None = None) -> PackHash:
    """Recompute one scenario's pack hash and compare it with the frozen manifest.

    Args:
        scenario_id: Scenario directory name under `scenarios/`, for example `backend-01`.
        evaluations_root: Evaluations root to read; `None` means this checkout's `evaluations/`,
            so a test or reviewer can point it at a copy without touching the repository.

    Returns:
        The recomputed hash, the digest the stored bytes must have, and every disagreement found:
        a stored file that is not the canonical serialisation, and a `manifest.json` entry whose
        `sha256` or `bytes` does not describe it. An empty `problems` tuple means the pack is frozen
        correctly.

    Raises:
        PackManifestError: If `pack.json` is missing, unreadable, not UTF-8 JSON, not a JSON object
            or not a valid `LessonSourcePack`. A manifest that cannot be read is reported as a
            problem instead, because it is drift about the pack rather than a broken pack.

    Notes:
        The two hashes in the result differ by the single trailing newline a stored fixture carries:
        `hash` covers the canonical payload, which is the contract's content, and `stored_sha256`
        covers the file's bytes, which is what the manifest records. Reporting both is what lets a
        reviewer re-hash by hand after an approved fixture change.
    """
    root = DEFAULT_EVALUATIONS_ROOT if evaluations_root is None else evaluations_root
    directory = root / SCENARIOS_DIRECTORY / scenario_id
    path = directory / PACK_FILENAME
    try:
        stored = path.read_bytes()
    except OSError as error:
        raise PackManifestError(
            f"{scenario_id}: {PACK_FILENAME} cannot be read: {error}"
        ) from error
    document = _parse_json_object(scenario_id, PACK_FILENAME, stored)
    try:
        canonical = pack_canonical_bytes(document)
        pack_hash_value = pack_hash(document)
        pack_id = _pack_id(document)
        stored_sha256 = stored_json_digest(canonical)
    except PackManifestError as error:
        # The document-level helpers have no scenario context; one prefix keeps every failure of
        # this command answerable to the scenario that was asked for.
        raise PackManifestError(f"{scenario_id}: {error}") from error

    problems: list[str] = []
    if stored != canonical + STORED_JSON_TERMINATOR:
        problems.append(
            f"{scenario_id}: {PACK_FILENAME}: the stored bytes are not the canonical serialisation "
            "(sorted keys, no insignificant whitespace, exactly one trailing newline)"
        )
    problems.extend(_manifest_problems(scenario_id, directory, canonical))
    return PackHash(
        pack_id=pack_id,
        hash=pack_hash_value,
        stored_sha256=stored_sha256,
        problems=tuple(problems),
    )


def _canonical_json(name: str, payload: object) -> bytes:
    """Encode one validated payload with the repository's canonical JSON encoder.

    Args:
        name: File name, used in the failure message.
        payload: Contract payload, as `pack_payload` or `citation_manifest_payload` returns it.

    Returns:
        Canonical JSON bytes: sorted keys, no insignificant whitespace, UTF-8, no trailing newline.

    Raises:
        PackManifestError: If the encoder refuses the payload, for example a float where an integer
            is meant. Wrapped so a caller of this module catches one failure type.
    """
    try:
        return canonical_json_bytes(payload)
    except InvalidDocumentFailure as error:
        raise PackManifestError(
            f"{name}: the canonical encoder refused the payload: {error.message}"
        ) from error


def _content_hash(name: str, payload: object) -> str:
    """Hash one validated payload with the repository's canonical payload hash.

    Args:
        name: File name, used in the failure message.
        payload: Contract payload, as `pack_payload` or `citation_manifest_payload` returns it.

    Returns:
        Sixty-four lowercase hexadecimal characters over the canonical payload bytes.

    Raises:
        PackManifestError: If the encoder refuses the payload; see `_canonical_json`.
    """
    try:
        return payload_content_hash(payload)
    except InvalidDocumentFailure as error:
        raise PackManifestError(
            f"{name}: the canonical encoder refused the payload: {error.message}"
        ) from error


def _pack_id(document: object) -> str:
    """Return the `pack:<uuid7>` identifier a validated pack document carries.

    Args:
        document: Parsed JSON value of a `pack.json`.

    Returns:
        The identifier, read from the validated payload so a malformed document cannot supply it.

    Raises:
        PackManifestError: If the document is not a valid pack; see `pack_payload`.
    """
    identifier = pack_payload(document)["id"]
    # The validated payload's `id` is a `PackId`, which is a string; the check keeps the boundary
    # honest without asserting over a value this module did not produce.
    return identifier if isinstance(identifier, str) else ""


def _citation_manifest(document: object) -> CitationManifest:
    """Validate a citation manifest document as E1's records.

    Args:
        document: Parsed JSON value of a `citations.json`.

    Returns:
        The validated manifest.

    Raises:
        PackManifestError: If a citation, passage or snapshot fails its contract, or the container
            carries an unknown or a missing key.
    """
    try:
        return CitationManifest.model_validate(document)
    except ValidationError as error:
        raise PackManifestError(
            f"{CITATION_FILENAME} does not match the citation manifest shape: {_summarise(error)}"
        ) from error


def _citation_order_key(citation: Citation) -> tuple[str, int, str, str, int, int]:
    """Return the total order a citation manifest sorts its citations by.

    Args:
        citation: One citation record.

    Returns:
        Pack identifier, pack version, snapshot, span and the two claim offsets: every field a
        citation is identified by, so two records that differ anywhere in that identity still sort
        deterministically.
    """
    return (
        citation.pack_id,
        citation.pack_version,
        citation.snapshot_id,
        citation.span_id,
        citation.claim_start,
        citation.claim_end,
    )


def _manifest_problems(scenario_id: str, directory: Path, canonical: bytes) -> tuple[str, ...]:
    """Compare one scenario's manifest entry for `pack.json` with the canonical payload.

    Args:
        scenario_id: Scenario directory name, used in every message.
        directory: Scenario directory holding `manifest.json`.
        canonical: Canonical bytes of the pack's payload.

    Returns:
        One problem per disagreeing field, naming what the manifest records and what the canonical
        pack hashes to, so a reviewer can record the new value by hand. Unreadable or invalid
        manifests are reported the same way rather than raised: they are drift about the pack.

    Notes:
        The recorded values are not repaired here. `check-fixtures` never rewrites a manifest and
        neither does this command: a changed hash stays a reviewed decision.
    """
    path = directory / MANIFEST_FILENAME
    try:
        raw = path.read_bytes()
    except OSError as error:
        return (f"{scenario_id}: {MANIFEST_FILENAME} cannot be read: {error}",)
    try:
        manifest = ScenarioManifest.model_validate(json.loads(raw.decode("utf-8")))
    except ValueError as error:
        # `JSONDecodeError`, `UnicodeDecodeError` and pydantic's `ValidationError` all derive from
        # `ValueError`, and all three mean the same thing here: this manifest cannot be trusted.
        return (
            f"{scenario_id}: {MANIFEST_FILENAME} does not match its schema: {_summarise(error)}",
        )

    recorded = manifest.files.get(PACK_FILENAME)
    if recorded is None:
        return (f"{scenario_id}: {PACK_FILENAME} is not listed in {MANIFEST_FILENAME}",)

    problems: list[str] = []
    expected_bytes = len(canonical) + len(STORED_JSON_TERMINATOR)
    expected_sha256 = stored_json_digest(canonical)
    if recorded.bytes != expected_bytes:
        problems.append(
            f"{scenario_id}: {PACK_FILENAME}: {MANIFEST_FILENAME} records {recorded.bytes} bytes "
            f"but the canonical pack is {expected_bytes} bytes"
        )
    if recorded.sha256 != expected_sha256:
        problems.append(
            f"{scenario_id}: {PACK_FILENAME}: {MANIFEST_FILENAME} records sha256 "
            f"{recorded.sha256} but the canonical pack hashes to {expected_sha256}"
        )
    return tuple(problems)


def _parse_json_object(location: str, name: str, data: bytes) -> dict[str, object]:
    """Decode one fixture file as a JSON object.

    Args:
        location: Scenario directory name, used in the failure message.
        name: File name, used in the failure message.
        data: File bytes as stored.

    Returns:
        The parsed JSON object, whose values stay `object` until a contract narrows them.

    Raises:
        PackManifestError: If the bytes are not UTF-8, not JSON, or not a JSON object.
    """
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise PackManifestError(
            f"{location}: {name}: not UTF-8 text (byte {error.start}: {error.reason})"
        ) from error
    try:
        loaded: object = json.loads(text)
    except json.JSONDecodeError as error:
        raise PackManifestError(
            f"{location}: {name}: not valid JSON ({error.msg} at line {error.lineno})"
        ) from error
    if not isinstance(loaded, Mapping):
        raise PackManifestError(f"{location}: {name}: must be a JSON object")
    # A JSON object's keys are strings by the grammar itself, so this cast restates the JSON shape
    # rather than hiding a type error.
    return cast("dict[str, object]", loaded)


def _summarise(error: ValueError) -> str:
    """Render one shape failure as a single report line.

    Args:
        error: Failure raised while validating a manifest; a pydantic `ValidationError`, a
            `JSONDecodeError` or a `UnicodeDecodeError`.

    Returns:
        For a validation failure, up to three `location: message` details joined by semicolons, with
        `<root>` for a failure about the whole document. Bounded because a badly shaped file can
        produce one error per element. Other failures render as their own message, which never
        contains fixture text.
    """
    if not isinstance(error, ValidationError):
        return str(error)
    details = error.errors(include_url=False)[:3]
    rendered = (
        f"{'.'.join(str(part) for part in detail['loc']) or '<root>'}: {detail['msg']}"
        for detail in details
    )
    return "; ".join(rendered)
