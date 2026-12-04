"""Authoritative list of committed JSON Schema artefacts and their deterministic rendering.

`SCHEMA_EXPORTS` is the only source of truth for what `roleward.dev export-schemas` writes and what
the drift test compares, so a model or enum cannot be silently left out of the committed set. The
rendering is byte-deterministic: sorted keys, two-space indent, UTF-8 and exactly one trailing
newline. `schema_drift` reports missing, stale and unexpected files without writing anything, while
`write_schema_set` is the only function that touches the generated directory.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from .base import StrictModel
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
from .journey import Journey, JourneyConstraints
from .knowledge import Concept, Relation, SharedEntity, Skill, Technology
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

#: Committed schema directory for wire contract version 1.
SCHEMA_V1_DIRECTORY: Final[Path] = Path(__file__).resolve().parent / "schema" / "v1"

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


def render_schema_set() -> dict[str, str]:
    """Render every exported contract to its committed file content.

    Returns:
        Mapping of file name to canonical JSON text, sorted by file name.
    """
    rendered = {export_name(target): render_schema(target) for target in SCHEMA_EXPORTS}
    return dict(sorted(rendered.items()))


def schema_drift(directory: Path = SCHEMA_V1_DIRECTORY) -> tuple[str, ...]:
    """Compare a schema directory with a fresh in-memory export without writing anything.

    Args:
        directory: Directory holding the committed `v1` schema files.

    Returns:
        Sorted problem descriptions prefixed `missing`, `stale` or `unexpected`; empty when the
        directory is exactly what a fresh export writes.
    """
    rendered = render_schema_set()
    problems: list[str] = []
    for name in sorted(rendered):
        path = directory / name
        if not path.is_file():
            problems.append(f"missing {name}")
            continue
        # Accept a CRLF checkout of the same content: Git's `core.autocrlf` policy is not drift.
        committed = path.read_bytes().replace(b"\r\n", b"\n")
        if committed != rendered[name].encode("utf-8"):
            problems.append(f"stale {name}")
    for path in sorted(directory.glob("*.json")):
        if path.name not in rendered:
            problems.append(f"unexpected {path.name}")
    return tuple(problems)


def write_schema_set(directory: Path = SCHEMA_V1_DIRECTORY) -> SchemaExportSummary:
    """Write the fresh export to a directory, leaving identical files untouched.

    Args:
        directory: Directory holding the committed `v1` schema files; created when absent.

    Returns:
        Summary of written, unchanged and removed file names.

    Raises:
        OSError: If the directory or a file cannot be read or written; the developer CLI lets it
            propagate so the process exits non-zero instead of reporting a false success.
    """
    directory.mkdir(parents=True, exist_ok=True)
    rendered = render_schema_set()
    written: list[str] = []
    unchanged: list[str] = []
    for name in sorted(rendered):
        path = directory / name
        content = rendered[name].encode("utf-8")
        if path.is_file() and path.read_bytes() == content:
            unchanged.append(name)
            continue
        path.write_bytes(content)
        written.append(name)
    removed: list[str] = []
    for stale_path in sorted(directory.glob("*.json")):
        if stale_path.name in rendered:
            continue
        stale_path.unlink()
        removed.append(stale_path.name)
    return SchemaExportSummary(
        written=tuple(written),
        unchanged=tuple(unchanged),
        removed=tuple(removed),
    )
