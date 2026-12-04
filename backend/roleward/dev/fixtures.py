"""Read-only loader for the frozen evaluation scenarios under `evaluations/`.

D-08 and ADR-003 fix `evaluations/` as the reviewed fixture root; `backend/tests/fixtures/` holds
only unit-level JSON, so gold labels and reviewed scenario content can never sit on the runtime
path by accident. This module turns one scenario directory into typed inputs and proves the content
is the bytes the manifest froze. It is developer and evaluation tooling: no service imports it,
nothing here runs at request time, and it opens no file for writing.

Three contracts hold here.

Trust boundary: a scenario directory, its `manifest.json` and every fixture file are untrusted
repository content. They are read as data and never executed, rendered or fetched. The manifest is
shape-validated against `evaluations/manifests/scenario.v1.json` before a single content byte is
read, so a malformed manifest cannot steer which files the loader opens.

Path safety: a manifest entry is rejected when it is absolute, contains a `''`, `.` or `..`
component, uses a backslash, names an `annotations` component, or resolves outside the scenario
directory or outside `evaluations/scenarios/`. Containment is checked on the resolved path, and a
symbolic link anywhere in a scenario is rejected, so neither link nor traversal can widen the
readable tree.

Hash contract: `sha256` and `bytes` describe the file exactly as stored — no newline translation,
no decoding, no normalisation. This is deliberately stricter than `check-migrations`, which
normalises CRLF because an Alembic revision is Python source: a fixture's annotated spans and
citation offsets are only meaningful over the exact bytes a reviewer hashed.

Typed inputs: the path table in `KnownInput` is closed. `citations.json` is typed through E1's
citation, passage and snapshot contracts because a citation offset is only checkable against a
stored snapshot, and bytes with no typed slot stay unread and are reported in `unknown_entries`, so
a new input shape still has to be added here deliberately.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import MappingProxyType
from typing import Final, Literal, cast

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)

from roleward.engine.contracts.ids import SpanId
from roleward.engine.contracts.journey import JourneyConstraints
from roleward.engine.contracts.notebook import Citation
from roleward.engine.contracts.sources import SourceSnapshot, SourceSpan

#: Repository root, resolved from this module (`backend/roleward/dev/fixtures.py`).
REPOSITORY_ROOT: Final[Path] = Path(__file__).resolve().parents[3]

#: Default fixture root (D-08); a caller may pass another root, which the tests do with `tmp_path`.
DEFAULT_EVALUATIONS_ROOT: Final[Path] = REPOSITORY_ROOT / "evaluations"

#: Subdirectory of the evaluations root that holds the scenario directories the loader may read.
SCENARIOS_DIRECTORY: Final[str] = "scenarios"

#: Subdirectory of the evaluations root that holds the reviewed schemas and split registries.
MANIFESTS_DIRECTORY: Final[str] = "manifests"

#: Per-scenario manifest schema, versioned by file name so a second format needs a new file.
SCENARIO_SCHEMA_FILENAME: Final[str] = "scenario.v1.json"

#: Gold-label directory. The loader rejects it by name; it never reads annotation content.
ANNOTATIONS_DIRECTORY: Final[str] = "annotations"

#: Manifest file inside each scenario directory. It cannot hash itself, so it is never listed.
MANIFEST_FILENAME: Final[str] = "manifest.json"

#: Directory holding the answer files of a scenario; only direct `*.txt` children are answers.
ANSWERS_DIRECTORY: Final[str] = "answers"

#: Suffix an answer file must use to be a typed answer input.
ANSWER_SUFFIX: Final[str] = ".txt"

#: Directory holding the source passages of a scenario; only direct `*.md` children are sources.
SOURCES_DIRECTORY: Final[str] = "sources"

#: Suffix a source passage must use to be a typed source input.
SOURCE_SUFFIX: Final[str] = ".md"

#: A lowercase hex SHA-256, the only digest form the manifest may record.
#:
#: Anchored with `^`/`$` because pydantic builds this pattern with the Rust `regex` crate, whose
#: `\A`/`\Z` escapes it rejects; the same text is the committed JSON Schema pattern, so the
#: documented shape and the enforced one cannot drift.
SHA256_PATTERN: Final[str] = r"^[0-9a-f]{64}$"

#: A parsed JSON value. Fixture JSON is untrusted data, so it is narrowed before it is read.
type JsonValue = None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]


class FixtureError(RuntimeError):
    """Raised when a scenario is not the frozen fixture set its manifest describes.

    Every message names the scenario directory and, when one file is at fault, that file's
    scenario-relative path, because a reader of a `check-fixtures` failure has to find the fixture
    without reproducing the loader's internals.
    """


class KnownInput(StrEnum):
    """Fixture paths the loader gives a type to.

    The last two members describe a path pattern rather than a literal path: a direct child of
    `answers/` with the `.txt` suffix, and a direct child of `sources/` with the `.md` suffix.

    Attributes:
        JOB: `job.txt`, the synthetic job advert as untrusted text.
        CANDIDATE: `candidate.txt`, the synthetic candidate claims as untrusted text.
        CONSTRAINTS: `constraints.json`, the preparation constraints as parsed JSON.
        REVIEW_CORRECTIONS: `review-corrections.json`, the reviewer's corrections as parsed JSON.
        PACK: `pack.json`, the scenario's source pack manifest as parsed JSON.
        CITATIONS: `citations.json`, the citation, passage and snapshot records a committed
            citation resolves against, typed through E1's contracts rather than kept as parsed
            JSON: an offset or an excerpt is only meaningful against a validated record.
        ANSWER: `answers/<name>.txt`, one assessment answer keyed by `<name>`.
        SOURCE: `sources/<name>.md`, one source passage keyed by `<name>`.
    """

    JOB = "job.txt"
    CANDIDATE = "candidate.txt"
    CONSTRAINTS = "constraints.json"
    REVIEW_CORRECTIONS = "review-corrections.json"
    PACK = "pack.json"
    CITATIONS = "citations.json"
    ANSWER = "answers/*.txt"
    SOURCE = "sources/*.md"


class ManifestFile(BaseModel):
    """Frozen identity of one fixture file.

    Attributes:
        bytes: Exact length of the file in bytes; never a character count, so a UTF-8 document is
            recorded at its stored size.
        sha256: Lowercase hex SHA-256 of the file bytes exactly as stored.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    bytes: int = Field(ge=0, strict=True)
    sha256: str = Field(pattern=SHA256_PATTERN)


class CitationManifest(BaseModel):
    """Typed `citations.json` of one scenario: what a committed citation resolves against.

    A citation is only checkable against the records it names, so the scenario's citation manifest
    carries them together: the snapshots the passages were read from, the exact passages, and the
    citations themselves. The records are E1 contracts and closed; the container is closed too, and
    its format version travels on each record's `schema_version` rather than on a field of its own,
    because no contract in this milestone defines a manifest document.

    Attributes:
        citations: Every citation the scenario expects to resolve, in display order.
        passages: Passages a citation or a coverage facet names, keyed by `span:<uuid7>`. E1's
            `SourceSpan` deliberately carries no identifier of its own, so the key is the span ID
            the pack, the coverage facets and the citation address, exactly as `manifest.files`
            keys a file by its path.
        snapshots: Immutable source snapshots the passages belong to, each once.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    citations: tuple[Citation, ...]
    passages: Mapping[SpanId, SourceSpan]
    snapshots: tuple[SourceSnapshot, ...]


class ScenarioManifest(BaseModel):
    """Validated `manifest.json` of one scenario, mirroring `scenario.v1.json`.

    The manifest is a repository artefact, not a wire payload, so it does not derive from
    `StrictModel`: it carries no `schema_version` literal, and its format version lives in the
    schema file name `scenario.v1.json`. It is still closed (`extra="forbid"`), because a manifest
    field the loader does not read must be an error rather than a comment nobody validates.

    Attributes:
        created_at: When the fixture set was frozen, with a timezone so the instant is unambiguous.
        files: Frozen file entries keyed by canonical scenario-relative POSIX path. The manifest
            itself is not a key, because a file cannot hash itself.
        notes: Reviewer note about the fixture set; may be empty, never personal data or a URL.
        synthetic: Always `True`; a fixture set that is not synthetic is not a fixture set.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    created_at: AwareDatetime
    files: Mapping[str, ManifestFile] = Field(min_length=1)
    notes: str
    synthetic: Literal[True]

    @field_validator("synthetic", mode="before")
    @classmethod
    def _require_json_true(cls, value: object) -> object:
        """Require the JSON literal `true`, not a truthy stand-in such as `1`.

        Args:
            value: Raw parsed value of the `synthetic` field.

        Returns:
            The unchanged value, so the `Literal[True]` annotation still performs its own check.

        Raises:
            ValueError: If the value is not the boolean `True`. Pydantic's lax mode coerces `1` to
                `True`, while the committed schema says `const: true`; requiring the literal keeps
                the enforced shape and the documented shape the same.
        """
        if value is not True:
            raise ValueError("synthetic must be the JSON boolean true")
        return value


@dataclass(frozen=True, slots=True)
class ScenarioInputs:
    """Typed, read-only view of one verified scenario.

    Attributes:
        scenario_id: Scenario directory name; the scenario's identity, because the manifest does
            not name itself.
        directory: Directory the content was read from, for messages and reviewer tooling.
        manifest: The validated manifest every value below was verified against.
        job_text: Decoded `job.txt`, or `None` when the scenario does not carry one. Untrusted
            text: an advert may contain instructions and they stay data.
        candidate_text: Decoded `candidate.txt`, or `None`. Untrusted self-report text.
        constraints: `constraints.json` read as B3's `JourneyConstraints`, or `None` when the file
            is absent or its shape is not the journey contract.
        constraints_document: Parsed JSON of `constraints.json` regardless of whether it matched
            the journey contract, so a scenario keeps its own representation.
        constraints_note: Why `constraints` is set or `None`, in one sentence, for the report.
        review_corrections: Parsed JSON of `review-corrections.json`, or `None`.
        pack: Parsed JSON of `pack.json`, or `None`; the source-pack contract arrives with E1.
        citations: Citations of `citations.json` as E1's `Citation` records, or empty when the
            scenario carries no citation manifest.
        passages: Passages of `citations.json` keyed by span ID, or empty. Each is an E1
            `SourceSpan`, so its excerpt was validated against its own width at load time; whether
            it equals the stored slice is proved by the invariant tests.
        snapshots: Source snapshots of `citations.json`, or empty.
        answers: Answer text keyed by file name without the `.txt` suffix.
        sources: Source passage text keyed by file name without the `.md` suffix.
        unknown_entries: Sorted manifest entries with no typed slot. They are reported, never
            loaded, so a new input shape is added to the loader deliberately.
    """

    scenario_id: str
    directory: Path
    manifest: ScenarioManifest
    job_text: str | None
    candidate_text: str | None
    constraints: JourneyConstraints | None
    constraints_document: JsonValue | None
    constraints_note: str
    review_corrections: JsonValue | None
    pack: JsonValue | None
    citations: tuple[Citation, ...]
    passages: Mapping[SpanId, SourceSpan]
    snapshots: tuple[SourceSnapshot, ...]
    answers: Mapping[str, str]
    sources: Mapping[str, str]
    unknown_entries: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FixtureCheck:
    """Outcome of verifying every scenario under one evaluations root.

    Attributes:
        scenarios: Number of scenario directories found, including any that failed verification.
        problems: Sorted problem descriptions; empty when every scenario is frozen and intact.
    """

    scenarios: int
    problems: tuple[str, ...]

    @property
    def status(self) -> str:
        """Return `"clean"` or `"drift"` for the machine-readable summary line."""
        return "drift" if self.problems else "clean"


def scenarios_directory(root: Path | None = None) -> Path:
    """Return the `scenarios/` directory the loader is allowed to read.

    Args:
        root: Evaluations root to resolve against; `None` means this checkout's `evaluations/`.

    Returns:
        The `scenarios/` path, which need not exist: before the first fixture lands the loader
        reports zero scenarios rather than an error, and D2 creates the directory with its content.
    """
    return (DEFAULT_EVALUATIONS_ROOT if root is None else root) / SCENARIOS_DIRECTORY


def discover_scenarios(root: Path | None = None) -> tuple[str, ...]:
    """List the scenario directories under an evaluations root, sorted by name.

    Args:
        root: Evaluations root to walk; `None` means this checkout's `evaluations/`.

    Returns:
        Sorted directory names, empty when `scenarios/` is absent. Every directory is a scenario
        whatever it is called, so nothing is skipped silently; only the manifest decides whether a
        scenario is valid.

    Notes:
        A non-directory directly under `scenarios/` is not a scenario and is not returned here;
        `check_fixtures` reports it as a problem instead of letting it pass unseen.
    """
    scenarios_root = scenarios_directory(root)
    if not scenarios_root.is_dir():
        return ()
    return tuple(sorted(path.name for path in scenarios_root.iterdir() if path.is_dir()))


def check_fixtures(root: Path | None = None) -> FixtureCheck:
    """Verify every scenario under an evaluations root without writing anything.

    Args:
        root: Evaluations root holding `scenarios/`; `None` means this checkout's `evaluations/`.
            A missing `scenarios/` directory is zero scenarios and a clean result, which is the
            state before D2 lands the first fixture.

    Returns:
        The number of scenario directories found and every problem found, sorted. An empty
        `problems` tuple means each scenario's manifest shape, path safety, file set and hashes all
        hold.

    Notes:
        One failing scenario does not stop the walk: each scenario is loaded independently, so one
        run reports every scenario that drifted. A file directly under `scenarios/` — `.gitkeep`
        included — is a problem, because that directory holds scenario directories only.
    """
    scenarios_root = scenarios_directory(root)
    if not scenarios_root.is_dir():
        return FixtureCheck(scenarios=0, problems=())
    names = discover_scenarios(root)
    problems: list[str] = []
    for name in names:
        try:
            load_scenario(name, root=root)
        except FixtureError as error:
            problems.append(str(error))
    for path in sorted(scenarios_root.iterdir()):
        if not path.is_dir():
            problems.append(f"{SCENARIOS_DIRECTORY}/{path.name}: is not a scenario directory")
    return FixtureCheck(scenarios=len(names), problems=tuple(sorted(problems)))


def load_scenario(scenario_id: str, *, root: Path | None = None) -> ScenarioInputs:
    """Load one scenario and prove it is the content its manifest froze.

    Args:
        scenario_id: Scenario directory name under `scenarios/`, never a path.
        root: Evaluations root to read; `None` means this checkout's `evaluations/`.

    Returns:
        The typed inputs, whose text and JSON values came from the bytes that were hashed.

    Raises:
        FixtureError: If the scenario id is not a plain directory name, the directory is missing or
            a symbolic link, the manifest is missing or does not match `scenario.v1.json`, an entry
            fails the path-safety rule, a listed file is missing, an unlisted file is present, a
            recorded `bytes` or `sha256` disagrees with the file, or a text or JSON input cannot be
            decoded.

    Notes:
        The order is itself a contract: shape, then path safety for every entry, then the file set,
        then hashes, then content. Nothing is opened as content before the manifest and every path
        are acceptable, and the bytes verified are the bytes parsed, so a file cannot change
        between the check and the read.
    """
    _require_scenario_id(scenario_id)
    scenarios_root = scenarios_directory(root)
    directory = scenarios_root / scenario_id
    if directory.is_symlink() or not directory.is_dir():
        raise FixtureError(f"{scenario_id}: no scenario directory at {directory}")
    if not directory.resolve().is_relative_to(scenarios_root.resolve()):
        raise FixtureError(f"{scenario_id}: scenario directory resolves outside {scenarios_root}")

    manifest = _load_manifest(scenario_id, directory)
    # Resolve every entry before reading one, so an escaping path fails on the rule rather than on
    # whatever happens to exist on disk.
    paths = {
        entry: _entry_path(scenario_id, directory, scenarios_root, entry)
        for entry in sorted(manifest.files)
    }
    present = _present_files(scenario_id, directory)
    _require_manifest_matches_disk(scenario_id, manifest, present)

    contents = {
        entry: _verified_bytes(scenario_id, entry, paths[entry], manifest.files[entry])
        for entry in sorted(manifest.files)
    }
    return _typed_inputs(scenario_id, directory, manifest, contents)


def _require_scenario_id(scenario_id: str) -> None:
    """Reject a scenario identifier that is not one plain directory name.

    Args:
        scenario_id: Caller-supplied scenario identifier, normally the directory name that D3's
            split registry and the evaluation reports will use.

    Raises:
        FixtureError: If the identifier is empty, hidden, carries a path separator, a drive or a
            `.`/`..` component. A scenario is addressed by name, never by path.
    """
    parts = PurePosixPath(scenario_id).parts
    if (
        scenario_id == ""
        or scenario_id.startswith(".")
        or "/" in scenario_id
        or "\\" in scenario_id
        or bool(PureWindowsPath(scenario_id).drive)
        or parts != (scenario_id,)
    ):
        raise FixtureError(f"scenario id {scenario_id!r} is not one plain directory name")


def _load_manifest(scenario_id: str, directory: Path) -> ScenarioManifest:
    """Read and shape-validate one scenario's manifest.

    Args:
        scenario_id: Scenario directory name, used in every failure message.
        directory: Scenario directory the manifest sits in.

    Returns:
        The validated manifest.

    Raises:
        FixtureError: If `manifest.json` is missing, unreadable, not UTF-8 JSON, not a JSON object,
            or does not match `scenario.v1.json`: an unknown field, a missing field, a malformed
            digest, a negative byte count, an empty file map, an absent synthetic marker or a
            timestamp without a timezone.

    Notes:
        The manifest is the one file a reviewer edits by hand, so a failure names the scenario and
        the offending field. Validation happens here, before any fixture content is read.
    """
    path = directory / MANIFEST_FILENAME
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise FixtureError(f"{scenario_id}: {MANIFEST_FILENAME} cannot be read: {error}") from error
    document = _parse_json(scenario_id, MANIFEST_FILENAME, raw)
    try:
        return ScenarioManifest.model_validate(document)
    except ValidationError as error:
        raise FixtureError(
            f"{scenario_id}: {MANIFEST_FILENAME} does not match {SCENARIO_SCHEMA_FILENAME}: "
            f"{_summarise_validation(error)}"
        ) from error


def _summarise_validation(error: ValidationError) -> str:
    """Flatten a pydantic validation failure into one report line.

    Args:
        error: Failure raised while validating a manifest or a constraints document.

    Returns:
        Up to three `location: message` details joined by semicolons, with `<root>` for a failure
        about the whole document. Bounded because a badly shaped file can produce one error per
        element, and a `check-fixtures` summary line must stay readable.

    Notes:
        A model can also raise a bare `ValueError` from a model validator; pydantic records those
        as one `model`-typed error, so they appear here like any other detail.
    """
    details = error.errors(include_url=False)[:3]
    rendered = (
        f"{'.'.join(str(part) for part in detail['loc']) or '<root>'}: {detail['msg']}"
        for detail in details
    )
    return "; ".join(rendered)


def _parse_json(scenario_id: str, entry: str, data: bytes) -> JsonValue:
    """Decode one fixture file as UTF-8 JSON.

    Args:
        scenario_id: Scenario directory name, used in the failure message.
        entry: Scenario-relative path of the file, used in the failure message.
        data: Verified file bytes.

    Returns:
        The parsed JSON value, typed as `JsonValue` so no untyped `Any` leaves this boundary.

    Raises:
        FixtureError: If the bytes are not UTF-8 or not valid JSON.
    """
    text = _decode_text(scenario_id, entry, data)
    try:
        return cast("JsonValue", json.loads(text))
    except json.JSONDecodeError as error:
        raise FixtureError(
            f"{scenario_id}: {entry}: not valid JSON ({error.msg} at line {error.lineno}, "
            f"column {error.colno})"
        ) from error


def _citation_manifest(scenario_id: str, entry: str, data: bytes) -> CitationManifest:
    """Validate one `citations.json` as E1's citation, passage and snapshot records.

    Args:
        scenario_id: Scenario directory name, used in the failure message.
        entry: Scenario-relative path of the file, used in the failure message.
        data: Verified file bytes.

    Returns:
        The validated manifest, whose records are E1 contracts rather than parsed JSON.

    Raises:
        FixtureError: If the bytes are not UTF-8 JSON, the container carries an unknown or a
            missing key, or one citation, passage or snapshot fails its contract. The message
            names the scenario, the file and the first failing field, and never quotes fixture
            text: an excerpt is content, not an error detail.

    Notes:
        Shape only. Whether a passage's excerpt equals the stored slice, whether its snapshot is
        one the pack selected, and whether the citation's claim span lands inside the answer are
        cross-file facts that the invariant tests and E3's structural validator own; validating
        them here would make the loader a second place to change when that policy moves.
    """
    document = _parse_json(scenario_id, entry, data)
    try:
        return CitationManifest.model_validate(document)
    except ValidationError as error:
        raise FixtureError(
            f"{scenario_id}: {entry}: does not match the citation manifest shape: "
            f"{_summarise_validation(error)}"
        ) from error


def _decode_text(scenario_id: str, entry: str, data: bytes) -> str:
    """Decode one fixture file as UTF-8 text.

    Args:
        scenario_id: Scenario directory name, used in the failure message.
        entry: Scenario-relative path of the file, used in the failure message.
        data: Verified file bytes.

    Returns:
        The decoded text, with no newline translation: the stored bytes decide the content.

    Raises:
        FixtureError: If the bytes are not valid UTF-8.
    """
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise FixtureError(
            f"{scenario_id}: {entry}: not UTF-8 text (byte {error.start}: {error.reason})"
        ) from error


def _entry_path(
    scenario_id: str,
    directory: Path,
    scenarios_root: Path,
    entry: str,
) -> Path:
    """Resolve one manifest entry inside the scenario tree, or reject it.

    Args:
        scenario_id: Scenario directory name, used in the failure message.
        directory: Scenario directory the manifest belongs to.
        scenarios_root: `evaluations/scenarios`, the outermost directory an entry may reach.
        entry: Manifest key, the scenario-relative POSIX path of one fixture file.

    Returns:
        The resolved path, guaranteed to lie inside both `directory` and `scenarios_root`.

    Raises:
        FixtureError: If the entry is empty, absolute, uses a backslash or a control character, is
            not canonical POSIX-relative, contains a `.` or `..` component, names the manifest
            itself or an `annotations` component, or resolves outside the scenario directory or
            `evaluations/scenarios/`.

    Notes:
        Lexical rules come first, so an escaping entry is rejected even when the file it names
        exists. Containment is then checked on the resolved path, so a symbolic link cannot widen
        the readable tree even if it is added later.
    """
    message = f"{scenario_id}: manifest entry {entry!r}"
    if entry == "" or entry != entry.strip():
        raise FixtureError(f"{message} is not a usable relative path")
    if "\\" in entry:
        raise FixtureError(f"{message} uses a backslash; manifest paths are POSIX relative paths")
    if any(ord(character) < 32 for character in entry):
        raise FixtureError(f"{message} contains a control character")
    if (
        Path(entry).is_absolute()
        or PureWindowsPath(entry).is_absolute()
        or PureWindowsPath(entry).drive
    ):
        raise FixtureError(f"{message} is absolute; manifest paths are relative to the scenario")
    if any(part in {"", ".", ".."} for part in entry.split("/")):
        raise FixtureError(
            f"{message} is not canonical: no empty, '.' or '..' component is allowed"
        )
    if entry == MANIFEST_FILENAME:
        raise FixtureError(f"{message} is the manifest itself, which cannot hash itself")
    if ANNOTATIONS_DIRECTORY in entry.split("/"):
        raise FixtureError(
            f"{message} names the {ANNOTATIONS_DIRECTORY!r} directory; gold labels are never "
            "loaded by the fixture loader"
        )

    resolved = (directory / entry).resolve()
    anchors = ((directory, "the scenario directory"), (scenarios_root, "scenarios/"))
    for anchor, described in anchors:
        if not resolved.is_relative_to(anchor.resolve()):
            raise FixtureError(f"{message} resolves outside {described}")
    return resolved


def _present_files(scenario_id: str, directory: Path) -> dict[str, Path]:
    """Map every file inside a scenario directory to its path.

    Args:
        scenario_id: Scenario directory name, used in the failure message.
        directory: Scenario directory to walk.

    Returns:
        Scenario-relative POSIX path to path for every file except the top-level manifest.

    Raises:
        FixtureError: If the tree contains a symbolic link. A frozen fixture set must not depend on
            a link target, because the hashed bytes would then live outside the reviewed tree.

    Notes:
        The walk sees hidden files and `.gitkeep` like any other file, so an unlisted placeholder is
        drift rather than something the loader quietly skips.
    """
    present: dict[str, Path] = {}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            relative = path.relative_to(directory).as_posix()
            raise FixtureError(
                f"{scenario_id}: {relative}: symbolic links are not allowed in a frozen scenario"
            )
        if not path.is_file():
            continue
        relative = path.relative_to(directory).as_posix()
        if relative == MANIFEST_FILENAME:
            continue
        present[relative] = path
    return present


def _require_manifest_matches_disk(
    scenario_id: str,
    manifest: ScenarioManifest,
    present: Mapping[str, Path],
) -> None:
    """Require the manifest and the scenario directory to name exactly the same files.

    Args:
        scenario_id: Scenario directory name, used in the failure message.
        manifest: Validated manifest of the scenario.
        present: Files found on disk, keyed by scenario-relative POSIX path.

    Raises:
        FixtureError: Naming the first missing file, or the first unlisted file. Both directions
            are drift: a listed file that is absent loses frozen content, and a present file the
            manifest does not record has no reviewed hash.
    """
    missing = sorted(set(manifest.files) - set(present))
    if missing:
        raise FixtureError(
            f"{scenario_id}: {missing[0]}: listed in {MANIFEST_FILENAME} but missing from the "
            "scenario directory"
        )
    unlisted = sorted(set(present) - set(manifest.files))
    if unlisted:
        raise FixtureError(
            f"{scenario_id}: {unlisted[0]}: file is not listed in {MANIFEST_FILENAME}; every "
            "fixture file, including a dotfile, must be frozen in the manifest"
        )


def _verified_bytes(
    scenario_id: str,
    entry: str,
    path: Path,
    recorded: ManifestFile,
) -> bytes:
    """Read one listed file and prove it is the bytes the manifest froze.

    Args:
        scenario_id: Scenario directory name, used in the failure message.
        entry: Scenario-relative path the manifest lists.
        path: Resolved path of that file inside the scenario directory.
        recorded: Manifest entry holding the frozen `bytes` and `sha256`.

    Returns:
        The file bytes exactly as stored, so the caller parses what was verified.

    Raises:
        FixtureError: If the path is not a regular file, its length differs from the manifest, or
            its SHA-256 differs from the manifest.

    Notes:
        The read is binary and the digest is over those exact bytes: no newline translation, no
        decoding, no normalisation. A fixture's annotated spans and citation offsets are only
        meaningful over the bytes a reviewer hashed.
    """
    if not path.is_file():
        raise FixtureError(
            f"{scenario_id}: {entry}: listed in {MANIFEST_FILENAME} but not a regular file"
        )
    data = path.read_bytes()
    if len(data) != recorded.bytes:
        raise FixtureError(
            f"{scenario_id}: {entry}: manifest records {recorded.bytes} bytes but the file is "
            f"{len(data)} bytes"
        )
    digest = hashlib.sha256(data).hexdigest()
    if digest != recorded.sha256:
        raise FixtureError(
            f"{scenario_id}: {entry}: sha256 mismatch; manifest records {recorded.sha256} but the "
            f"file is {digest}"
        )
    return data


def _classify_entry(entry: str) -> KnownInput | None:
    """Classify one manifest entry as a known scenario input.

    Args:
        entry: Canonical scenario-relative POSIX path from a validated manifest.

    Returns:
        The matching `KnownInput`, or `None` when the loader has no typed slot for the entry.

    Notes:
        An answer or a source is only a direct child of its directory with the expected suffix, so
        `answers/retry/second.txt` and `answers/notes.md` are reported as unknown rather than
        folded into the same key as a recognised file.
    """
    if entry == KnownInput.JOB.value:
        return KnownInput.JOB
    if entry == KnownInput.CANDIDATE.value:
        return KnownInput.CANDIDATE
    if entry == KnownInput.CONSTRAINTS.value:
        return KnownInput.CONSTRAINTS
    if entry == KnownInput.REVIEW_CORRECTIONS.value:
        return KnownInput.REVIEW_CORRECTIONS
    if entry == KnownInput.PACK.value:
        return KnownInput.PACK
    if entry == KnownInput.CITATIONS.value:
        return KnownInput.CITATIONS
    if entry.startswith(f"{ANSWERS_DIRECTORY}/") and entry.endswith(ANSWER_SUFFIX):
        name = entry[len(ANSWERS_DIRECTORY) + 1 : -len(ANSWER_SUFFIX)]
        if name and "/" not in name:
            return KnownInput.ANSWER
    if entry.startswith(f"{SOURCES_DIRECTORY}/") and entry.endswith(SOURCE_SUFFIX):
        name = entry[len(SOURCES_DIRECTORY) + 1 : -len(SOURCE_SUFFIX)]
        if name and "/" not in name:
            return KnownInput.SOURCE
    return None


def _journey_constraints(document: JsonValue) -> tuple[JourneyConstraints | None, str]:
    """Read a `constraints.json` document as B3's frozen journey constraints.

    Args:
        document: Parsed JSON value of `constraints.json`.

    Returns:
        The validated `JourneyConstraints` and a note, or `None` and the reason the document was
        kept as parsed JSON instead.

    Notes:
        `JourneyConstraints` is the only contract an existing constraints file can be checked
        against (B3), so it is used when the shape fits. A fixture may legitimately carry another
        representation — a draft form payload, a per-story capacity table — and rejecting the
        scenario for that would turn the freezing gate into a schema gate; the parsed JSON stays
        available as `constraints_document` and the reason is reported in `constraints_note`.
        Validation never mutates the document.
    """
    try:
        constraints = JourneyConstraints.model_validate(document)
    except ValidationError as error:
        return None, f"kept as parsed JSON: {_summarise_validation(error)}"
    weeks = len(constraints.week_capacity_minutes)
    return constraints, (
        f"validated as JourneyConstraints (mode={constraints.mode.value}, weeks={weeks})"
    )


def _typed_inputs(
    scenario_id: str,
    directory: Path,
    manifest: ScenarioManifest,
    contents: Mapping[str, bytes],
) -> ScenarioInputs:
    """Parse verified bytes into the typed inputs a scenario exposes.

    Args:
        scenario_id: Scenario directory name, used in every failure message.
        directory: Scenario directory the content came from.
        manifest: The validated manifest the content was verified against.
        contents: Verified bytes keyed by scenario-relative path; exactly the manifest's files.

    Returns:
        The typed inputs, with every unrecognised entry reported rather than loaded.

    Raises:
        FixtureError: If a text input is not UTF-8 or a JSON input is not valid JSON.

    Notes:
        Only a fixed set of paths carries a type: six top-level files, direct children of
        `answers/` ending in `.txt` and direct children of `sources/` ending in `.md`. Everything
        else stays unread and is listed in `unknown_entries`, so a new input shape is added here
        deliberately instead of arriving through a fixture unnoticed.
    """
    job_text: str | None = None
    candidate_text: str | None = None
    constraints_document: JsonValue | None = None
    review_corrections: JsonValue | None = None
    pack: JsonValue | None = None
    citation_manifest: CitationManifest | None = None
    answers: dict[str, str] = {}
    sources: dict[str, str] = {}
    unknown: list[str] = []

    for entry in sorted(contents):
        data = contents[entry]
        match _classify_entry(entry):
            case KnownInput.JOB:
                job_text = _decode_text(scenario_id, entry, data)
            case KnownInput.CANDIDATE:
                candidate_text = _decode_text(scenario_id, entry, data)
            case KnownInput.CONSTRAINTS:
                constraints_document = _parse_json(scenario_id, entry, data)
            case KnownInput.REVIEW_CORRECTIONS:
                review_corrections = _parse_json(scenario_id, entry, data)
            case KnownInput.PACK:
                pack = _parse_json(scenario_id, entry, data)
            case KnownInput.CITATIONS:
                citation_manifest = _citation_manifest(scenario_id, entry, data)
            case KnownInput.ANSWER:
                answers[PurePosixPath(entry).stem] = _decode_text(scenario_id, entry, data)
            case KnownInput.SOURCE:
                sources[PurePosixPath(entry).stem] = _decode_text(scenario_id, entry, data)
            case _:
                unknown.append(entry)

    if constraints_document is None:
        constraints: JourneyConstraints | None = None
        constraints_note = "no constraints.json in this scenario"
    else:
        constraints, constraints_note = _journey_constraints(constraints_document)

    return ScenarioInputs(
        scenario_id=scenario_id,
        directory=directory,
        manifest=manifest,
        job_text=job_text,
        candidate_text=candidate_text,
        constraints=constraints,
        constraints_document=constraints_document,
        constraints_note=constraints_note,
        review_corrections=review_corrections,
        pack=pack,
        citations=() if citation_manifest is None else citation_manifest.citations,
        passages=MappingProxyType(
            {} if citation_manifest is None else dict(citation_manifest.passages)
        ),
        snapshots=() if citation_manifest is None else citation_manifest.snapshots,
        answers=MappingProxyType(answers),
        sources=MappingProxyType(sources),
        unknown_entries=tuple(unknown),
    )
