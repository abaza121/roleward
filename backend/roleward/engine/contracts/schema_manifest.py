"""Authoritative list of committed JSON Schema artefacts and their deterministic rendering.

`SCHEMA_SETS` is the only source of truth for what `roleward.dev export-schemas` writes and what the
drift test compares, so a model or enum cannot be silently left out of the committed set. Every wire
contract version has its own directory and manifest: `schema/v1/` holds the frozen v1 contracts and
`schema/v2/` holds the additive contracts the F-03 claim event published beside them. The rendering
is byte-deterministic: sorted keys, two-space indent, UTF-8 and exactly one trailing newline.
`schema_drift` reports missing, stale and unexpected files without writing anything, while
`write_schema_set` is the only function that touches a generated directory.

v1 is frozen rather than regenerated. Publishing v2 added a directory and a manifest entry and never
rewrote a committed v1 byte, so an existing v1 document keeps decoding exactly as before; a v2
record is reached only by a consumer that opts in by name, because no v2 grammar is substituted
into a v1 schema. `CONTRACT_SCHEMA_VERSION` stays 1 because the claim event added history beside the
v1 set rather than moving the shared version.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from .base import CONTRACT_SCHEMA_VERSION, StrictModel
from .claim import CLAIM_SCHEMA_VERSION, CompetencyClaim
from .enums import (
    CoverageState,
    ErrorCode,
    OperationStatus,
    RelationType,
    RubricOutcome,
    SkillState,
    WorkflowStatus,
)
from .envelope import CommitReceipt, OperationRefs, OperationResult, Usage, Warning
from .evidence import Evidence
from .gap_analysis import GapAnalysis
from .journey import Journey, JourneyConstraints
from .knowledge import Concept, Relation, RelationV2, SharedEntity, Skill, Technology
from .notebook import (
    Citation,
    CoverageFacet,
    CoverageReport,
    LearningNotebook,
    LessonSourcePack,
    NotebookNote,
    ResearchBudget,
    ResearchRun,
    SourceEvaluation,
    SourcePackRef,
)
from .planning import (
    Activity,
    LearningObjective,
    PlanInputVersion,
    PlanVersion,
    PlanWeek,
    ScheduleProblem,
    ScheduleValidation,
    UncoveredObjective,
    WeekLoad,
)
from .profile import CandidateProfileVersion, Experience, ProfileCorrection
from .requirements import GapRecord, JobSnapshot, Requirement
from .scope import Scope
from .sources import SourceSnapshot, SourceSpan

#: JSON Schema dialect every exported file declares; matches pydantic's default dialect.
JSON_SCHEMA_DIALECT: Final[str] = "https://json-schema.org/draft/2020-12/schema"

#: Committed schema root; one subdirectory per wire contract version.
SCHEMA_ROOT: Final[Path] = Path(__file__).resolve().parent / "schema"

#: Committed schema directory for wire contract version 1, frozen when I1.10 published v2.
SCHEMA_V1_DIRECTORY: Final[Path] = SCHEMA_ROOT / "v1"

#: Committed schema directory for wire contract version 2, added by the F-03 claim event.
SCHEMA_V2_DIRECTORY: Final[Path] = SCHEMA_ROOT / "v2"

#: A contract that is exported as one JSON Schema file.
type SchemaTarget = type[StrictModel] | type[StrEnum]

#: Every contract exported to `schema/v1/`: the closed enums of `enums.py`, then the scope,
#: envelope, knowledge, source, notebook and journey-scoped models.
#:
#: Adding a model or enum to the contract package means adding it here in the same change; the
#: drift test proves the manifest, the committed files and a fresh export all agree. The
#: knowledge, source, notebook, journey, profile, requirement, planning and evidence vocabularies
#: are defined in their own modules, not in `enums.py`, so they are mirrored to JSON Schema through
#: the models that use them instead of as standalone enum files.
#:
#: `SharedEntity` is exported although it is the shared base of the three entity types: it is the
#: one schema that validates "any canonical shared entity", and it shares the closed field set the
#: concrete types refine. `ScheduleValidation`, `WeekLoad` and `ScheduleProblem` are exported
#: because they are the typed result `validate_schedule` returns to the API, not only an internal
#: helper.
SCHEMA_EXPORTS: Final[tuple[SchemaTarget, ...]] = (
    CoverageState,
    ErrorCode,
    OperationStatus,
    RelationType,
    RubricOutcome,
    SkillState,
    WorkflowStatus,
    Scope,
    CommitReceipt,
    OperationRefs,
    OperationResult,
    Usage,
    Warning,
    SharedEntity,
    Skill,
    Concept,
    Technology,
    Relation,
    SourceSnapshot,
    SourceSpan,
    CoverageFacet,
    CoverageReport,
    LessonSourcePack,
    SourcePackRef,
    LearningNotebook,
    NotebookNote,
    Citation,
    SourceEvaluation,
    ResearchBudget,
    ResearchRun,
    JourneyConstraints,
    Journey,
    Experience,
    ProfileCorrection,
    CandidateProfileVersion,
    JobSnapshot,
    Requirement,
    GapRecord,
    LearningObjective,
    Activity,
    PlanWeek,
    UncoveredObjective,
    PlanInputVersion,
    PlanVersion,
    WeekLoad,
    ScheduleProblem,
    ScheduleValidation,
    Evidence,
)

#: Every contract exported to `schema/v2/` — the additive contracts of the contract-version events.
#:
#: Version 2 is additive, not a replacement. `CompetencyClaim` and `RelationV2` publish here while
#: every contract above keeps its v1 file and hash, so an existing v1 document and an opted-in v2
#: consumer both decode without either grammar widening the other. A contract belongs in the version
#: that declares it, and adding one here never edits a `schema/v1/` file. `RelationV2` is the edge
#: that can carry a `claim:` endpoint; the frozen v1 `Relation` keeps its own file and grammar, so a
#: consumer that names a v1 contract cannot receive a document with a v2 endpoint pattern.
#:
#: `GapAnalysis` is the second version event: IDD §5.2's gap projection with the typed basis and
#: pinned lineage plan §5's candidate-evidence decision requires. It shares the `gap:<uuid7>`
#: record identity with the frozen v1 `GapRecord`, so `gap_analysis.GAP_ANALYSIS_SCHEMA_VERSION`
#: names the version this set publishes and the store selects between the two models from the
#: version each stored payload declares.
SCHEMA_V2_EXPORTS: Final[tuple[SchemaTarget, ...]] = (CompetencyClaim, RelationV2, GapAnalysis)


@dataclass(frozen=True, slots=True)
class SchemaSet:
    """One committed contract-version directory and the contracts exported into it.

    Attributes:
        version: Wire contract version every contract in the set declares. v1 keeps
            `CONTRACT_SCHEMA_VERSION`, because a version event adds history beside it rather than
            moving the shared value.
        directory: Committed directory holding this version's `*.json` files.
        exports: Contracts the version publishes, in manifest order.
    """

    version: int
    directory: Path
    exports: tuple[SchemaTarget, ...]

    @property
    def label(self) -> str:
        """Return the version's directory name (`v1`, `v2`), used to qualify a drift problem."""
        return self.directory.name


#: The frozen v1 contract set: publishing v2 changes none of its files, bytes or grammar.
SCHEMA_V1_SET: Final[SchemaSet] = SchemaSet(
    version=CONTRACT_SCHEMA_VERSION,
    directory=SCHEMA_V1_DIRECTORY,
    exports=SCHEMA_EXPORTS,
)

#: The additive v2 contract set the F-03 claim event published beside v1.
SCHEMA_V2_SET: Final[SchemaSet] = SchemaSet(
    version=CLAIM_SCHEMA_VERSION,
    directory=SCHEMA_V2_DIRECTORY,
    exports=SCHEMA_V2_EXPORTS,
)

#: Every committed version, in the order `export-schemas` writes them.
SCHEMA_SETS: Final[tuple[SchemaSet, ...]] = (SCHEMA_V1_SET, SCHEMA_V2_SET)


@dataclass(frozen=True, slots=True)
class SchemaExportSummary:
    """Names of schema files written, left unchanged and removed by one export.

    Attributes:
        written: Files whose committed content differed and were rewritten.
        unchanged: Files already byte-identical to the fresh export.
        removed: Unexpected `*.json` files deleted from the generated directory.
    """

    written: tuple[str, ...]
    unchanged: tuple[str, ...]
    removed: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SchemaEntry:
    """One exported contract as the manifest records it: its version, file name and hash.

    Attributes:
        version: Wire contract version the contract declares.
        name: Committed file name inside the version's directory.
        sha256: Lowercase SHA-256 of the contract's canonical UTF-8 bytes.
    """

    version: int
    name: str
    sha256: str

    @property
    def qualified_name(self) -> str:
        """Return the version-qualified file name, for example `v2/CompetencyClaim.json`."""
        return f"v{self.version}/{self.name}"


def export_name(target: SchemaTarget) -> str:
    """Return the committed file name for one exported contract.

    Args:
        target: Contract class in `SCHEMA_EXPORTS`.

    Returns:
        The class's exported name with a `.json` suffix.
    """
    return f"{target.__name__}.json"


def _render_json(document: dict[str, object]) -> str:
    """Serialise a schema document to its canonical committed text.

    Args:
        document: JSON Schema document; keys are plain strings and values are JSON-serialisable.

    Returns:
        Sorted-key, two-space-indented JSON ending in exactly one newline.
    """
    return (
        json.dumps(
            document,
            sort_keys=True,
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n"
    )


def render_schema(target: SchemaTarget) -> str:
    """Render one exported contract to deterministic JSON Schema text.

    Args:
        target: A `StrEnum` vocabulary or a `StrictModel` contract.

    Returns:
        Canonical JSON text for the contract's validation schema.
    """
    if issubclass(target, StrEnum):
        members = [member.value for member in target.__members__.values()]
        document: dict[str, object] = {
            "$schema": JSON_SCHEMA_DIALECT,
            "enum": members,
            "title": target.__name__,
            "type": "string",
        }
        return _render_json(document)
    # `SchemaTarget` admits only the two contract kinds, so the remaining branch is a model.
    model_document: dict[str, object] = dict(target.model_json_schema(mode="validation"))
    model_document["$schema"] = JSON_SCHEMA_DIALECT
    return _render_json(model_document)


def schema_digest(target: SchemaTarget) -> str:
    """Return the SHA-256 of one contract's canonical committed bytes.

    Args:
        target: Contract class listed in one `SchemaSet`.

    Returns:
        Lowercase hex digest of the UTF-8 text `render_schema` produces, so the value is independent
        of the platform that wrote the file and of a checkout's line-ending policy.
    """
    return hashlib.sha256(render_schema(target).encode("utf-8")).hexdigest()


def render_schema_set(schema_set: SchemaSet) -> dict[str, str]:
    """Render every contract of one committed version to its file content.

    Args:
        schema_set: Version and manifest whose contracts are rendered.

    Returns:
        Mapping of file name to canonical JSON text, sorted by file name.
    """
    rendered = {export_name(target): render_schema(target) for target in schema_set.exports}
    return dict(sorted(rendered.items()))


def manifest_entries() -> tuple[SchemaEntry, ...]:
    """Return every exported contract as the manifest records it.

    Returns:
        One entry per contract across every committed version, sorted by version and file name,
        each carrying the wire version it declares and the SHA-256 of its canonical bytes. A model
        that exists in the package but not here is exactly the omission the manifest prevents.
    """
    entries = (
        SchemaEntry(
            version=schema_set.version,
            name=export_name(target),
            sha256=schema_digest(target),
        )
        for schema_set in SCHEMA_SETS
        for target in schema_set.exports
    )
    return tuple(sorted(entries, key=lambda entry: (entry.version, entry.name)))


def schema_drift(schema_set: SchemaSet, directory: Path | None = None) -> tuple[str, ...]:
    """Compare one version's schema directory with a fresh export without writing anything.

    Args:
        schema_set: Version and manifest whose contracts are compared.
        directory: Directory to compare against; defaults to the version's committed directory, so
            a caller can check one export in a temporary copy.

    Returns:
        Sorted problem descriptions prefixed with the version (`v1/`, `v2/`) and `missing`, `stale`
        or `unexpected`; empty when the directory is exactly what a fresh export writes.
    """
    target_directory = schema_set.directory if directory is None else directory
    rendered = render_schema_set(schema_set)
    prefix = f"{schema_set.label}/"
    problems: list[str] = []
    for name in sorted(rendered):
        path = target_directory / name
        if not path.is_file():
            problems.append(f"missing {prefix}{name}")
            continue
        # Accept a CRLF checkout of the same content: Git's `core.autocrlf` policy is not drift.
        committed = path.read_bytes().replace(b"\r\n", b"\n")
        if committed != rendered[name].encode("utf-8"):
            problems.append(f"stale {prefix}{name}")
    for path in sorted(target_directory.glob("*.json")):
        if path.name not in rendered:
            problems.append(f"unexpected {prefix}{path.name}")
    return tuple(problems)


def schema_sets_drift() -> tuple[str, ...]:
    """Compare every committed schema directory with its fresh export.

    Returns:
        Sorted drift problems from every version; empty when each committed directory is what a
        fresh export writes. A missing v2 entry therefore reports `missing v2/CompetencyClaim.json`
        instead of passing because only v1 happened to be checked.
    """
    return tuple(
        sorted(problem for schema_set in SCHEMA_SETS for problem in schema_drift(schema_set))
    )


def write_schema_set(schema_set: SchemaSet, directory: Path | None = None) -> SchemaExportSummary:
    """Write one version's fresh export to a directory, leaving identical files untouched.

    Args:
        schema_set: Version and manifest whose contracts are written.
        directory: Directory to write; defaults to the version's committed directory and is created
            when absent.

    Returns:
        Summary of written, unchanged and removed file names for that version.

    Raises:
        OSError: If the directory or a file cannot be read or written; the developer CLI lets it
            propagate so the process exits non-zero instead of reporting a false success.
    """
    target_directory = schema_set.directory if directory is None else directory
    target_directory.mkdir(parents=True, exist_ok=True)
    rendered = render_schema_set(schema_set)
    written: list[str] = []
    unchanged: list[str] = []
    for name in sorted(rendered):
        path = target_directory / name
        content = rendered[name].encode("utf-8")
        if path.is_file() and path.read_bytes() == content:
            unchanged.append(name)
            continue
        path.write_bytes(content)
        written.append(name)
    removed: list[str] = []
    for stale_path in sorted(target_directory.glob("*.json")):
        if stale_path.name in rendered:
            continue
        stale_path.unlink()
        removed.append(stale_path.name)
    return SchemaExportSummary(
        written=tuple(written),
        unchanged=tuple(unchanged),
        removed=tuple(removed),
    )


def write_schema_sets() -> dict[str, SchemaExportSummary]:
    """Write every committed version and report one summary per version.

    Returns:
        Mapping of version label (`v1`, `v2`) to that version's export summary. Writing v2 leaves
        every byte-stable v1 file unchanged, so a clean run reports `v1` as entirely unchanged.

    Raises:
        OSError: If a schema directory or file cannot be read or written.
    """
    return {schema_set.label: write_schema_set(schema_set) for schema_set in SCHEMA_SETS}
