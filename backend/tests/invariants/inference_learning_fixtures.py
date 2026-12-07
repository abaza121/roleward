"""Test-support adapter mapping frozen inference learning cases to pinned stage outcomes.

INF-E01 fixes the four learning-generation stages later benchmark cards run: catalog research, a
source pack, one lesson and one curriculum draft. `evaluations/inference/learning-manifest.json`
is the closed registry of those cases and `learning-expectations.json` pins what each one must
observe. This module is the fixture map between the two: it loads the registry, refuses a document
that drifted from the documented shape, and replays a case's pinned outcome.

Nothing here is production code or a benchmark. `run_scripted_stage` reads no file, calls no model,
provider, clock, database or network and mints no identifier: a case's outcome, facts, limitations,
unmeasured notes, timestamp and trace identifiers are all fixture literals. INF-E03 to INF-E05
replace this map with the real research, pack, lesson and planning ports and compare those outcomes
against the same pinned facts. No module under `roleward/**` may import it, and the invariant suite
proves it imports nothing from `roleward`, `socket`, `time`, `os`, `sqlite3` or a provider adapter.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Final, cast

#: Directory under an evaluations root that holds the learning registry and its expectations.
DIRECTORY_NAME: Final[str] = "inference"

#: The registry file, relative to the inference directory.
MANIFEST_FILENAME: Final[str] = "learning-manifest.json"

#: The one expectations file every case resolves, relative to the inference directory.
EXPECTATIONS_FILENAME: Final[str] = "learning-expectations.json"

#: Closed document identifiers of the two fixture documents.
MANIFEST_DOCUMENT: Final[str] = "roleward.inference-learning-manifest"
EXPECTATIONS_DOCUMENT: Final[str] = "roleward.inference-learning-expectations"

#: The only schema version this adapter understands; a future shape needs a code change.
SCHEMA_VERSION: Final[int] = 1

#: The fixed scripted instant an outcome records, so no replay can drift with the wall clock.
FIXTURE_TIMESTAMP: Final[str] = "2026-12-07T00:00:00Z"

#: The frozen order of the eight curriculum sections (IDD 7.1; Engine Spec 12).
SECTION_COUNT: Final[int] = 8

#: The frozen count of appendices every curriculum document carries (IDD 7.1).
APPENDIX_COUNT: Final[int] = 3

#: Document-level keys of both fixture documents, exactly.
DOCUMENT_KEYS: Final[frozenset[str]] = frozenset(
    {"document", "schema_version", "synthetic", "created_at", "notes", "cases"}
)

#: Keys every manifest case carries, whatever its stage.
BASE_CASE_KEYS: Final[frozenset[str]] = frozenset(
    {
        "case_id",
        "version",
        "stage",
        "scenario",
        "source_versions",
        "budget",
        "expectations",
        "notes",
    }
)

#: Keys of one string identifier or version pair.
PAIR_KEYS: Final[frozenset[str]] = frozenset({"source_id", "version"})
PACK_KEYS: Final[frozenset[str]] = frozenset({"pack_id", "version"})
RUBRIC_KEYS: Final[frozenset[str]] = frozenset({"rubric_id", "version"})
BUDGET_KEYS: Final[frozenset[str]] = frozenset({"max_queries", "max_bytes"})
CLAIM_KEYS: Final[frozenset[str]] = frozenset({"claim", "span_ids"})
EDGE_KEYS: Final[frozenset[str]] = frozenset({"before_objective_id", "after_objective_id"})
EXPECTATION_KEYS: Final[frozenset[str]] = frozenset(
    {"case_id", "version", "stage", "outcome", "facts", "limitations", "unmeasured"}
)
SPAN_KEYS: Final[frozenset[str]] = frozenset({"span_id", "snapshot_id", "start", "end", "locator"})
UNCOVERED_KEYS: Final[frozenset[str]] = frozenset({"objective_id", "reason"})

#: A lowercase slug, which keeps a case identifier stable and referable in a receipt.
CASE_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9-]{2,63}$")

#: A canonical `kind:value` identifier such as `source:0192c0de-...` or `rubric:api-idempotency`.
IDENTIFIER_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_-]*:[A-Za-z0-9._:-]+$")

#: An RFC 3339 date-time with a mandatory timezone, the fixture timestamp convention.
TIMESTAMP_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)

#: Text shapes no synthetic outcome may carry, whatever field it appears in.
PRIVATE_TEXT_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("a URL", re.compile(r"\b(?:https?|ftp|file)://", re.IGNORECASE)),
    ("a web host", re.compile(r"\bwww\.", re.IGNORECASE)),
    ("an email address", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("an absolute path", re.compile(r"(?:[A-Za-z]:[\\/]|(?<![\w.])/[A-Za-z0-9._-]+)")),
    (
        "a credential",
        re.compile(
            r"\b(?:sk-[A-Za-z0-9]{8,}|api[_-]?key\s*[:=]|bearer\s+[A-Za-z0-9._-]{8,}"
            r"|password\s*[:=]|secret\s*[:=])",
            re.IGNORECASE,
        ),
    ),
)

#: Fact names that would mean a private record or a provider payload leaked into an outcome.
PRIVATE_FACT_KEYS: Final[frozenset[str]] = frozenset(
    {
        "answer",
        "body",
        "candidate",
        "choices",
        "cv",
        "email",
        "excerpt",
        "journey",
        "learner",
        "messages",
        "model",
        "owner",
        "profile",
        "prompt",
        "reasoning",
        "response",
        "source_text",
        "usage",
    }
)


class LearningStage(StrEnum):
    """The four learning-generation stages a case can pin (plan-infer section 4).

    Attributes:
        CATALOG_RESEARCH: Reviewed-catalog lookup followed by bounded public research.
        SOURCE_PACK: Source-pack preparation, including reuse of a stored version.
        LESSON: One lesson materialised for one activity against one pack version.
        CURRICULUM: One bounded curriculum draft with prerequisites and the eight sections.
    """

    CATALOG_RESEARCH = "catalog_research"
    SOURCE_PACK = "source_pack"
    LESSON = "lesson"
    CURRICULUM = "curriculum"


class StageOutcomeKind(StrEnum):
    """The closed set of observable outcomes a scripted stage can report.

    Attributes:
        READY: The stage produced a pack whose every required facet is covered.
        REUSED: The stage returned a stored pack version and acquired nothing.
        LIMITED: The stage delivered with a named facet or conflict it could not resolve.
        BLOCKED: The stage delivered nothing because no permitted evidence exists.
        COMPLETE: The stage produced a lesson or draft with every required input pinned.
    """

    READY = "ready"
    REUSED = "reused"
    LIMITED = "limited"
    BLOCKED = "blocked"
    COMPLETE = "complete"


#: Outcomes each stage may report; an outcome outside its stage is a fixture defect.
STAGE_OUTCOMES: Final[Mapping[LearningStage, frozenset[StageOutcomeKind]]] = MappingProxyType(
    {
        LearningStage.CATALOG_RESEARCH: frozenset(
            {StageOutcomeKind.READY, StageOutcomeKind.LIMITED, StageOutcomeKind.BLOCKED}
        ),
        LearningStage.SOURCE_PACK: frozenset(
            {
                StageOutcomeKind.READY,
                StageOutcomeKind.REUSED,
                StageOutcomeKind.LIMITED,
                StageOutcomeKind.BLOCKED,
            }
        ),
        LearningStage.LESSON: frozenset(
            {StageOutcomeKind.COMPLETE, StageOutcomeKind.LIMITED, StageOutcomeKind.BLOCKED}
        ),
        LearningStage.CURRICULUM: frozenset({StageOutcomeKind.COMPLETE, StageOutcomeKind.LIMITED}),
    }
)

OBJECTIVE_KEYS: Final[frozenset[str]] = frozenset({"objective_id", "objective_version"})
LESSON_KEYS: Final[frozenset[str]] = frozenset(
    {"objective_id", "objective_version", "pack", "activity_id", "rubric", "citation_alternatives"}
)
CURRICULUM_KEYS: Final[frozenset[str]] = frozenset(
    {
        "approved_objective_ids",
        "prerequisite_edges",
        "weekly_capacity_minutes",
        "uncovered_objective_ids",
        "section_names",
        "appendix_names",
    }
)

#: Manifest case keys per stage, as an exact set.
STAGE_CASE_KEYS: Final[Mapping[LearningStage, frozenset[str]]] = MappingProxyType(
    {
        LearningStage.CATALOG_RESEARCH: BASE_CASE_KEYS | OBJECTIVE_KEYS,
        LearningStage.SOURCE_PACK: BASE_CASE_KEYS | OBJECTIVE_KEYS | {"pack"},
        LearningStage.LESSON: BASE_CASE_KEYS | LESSON_KEYS,
        LearningStage.CURRICULUM: BASE_CASE_KEYS | CURRICULUM_KEYS,
    }
)

#: Expected-fact keys per stage, as an exact set.
STAGE_FACT_KEYS: Final[Mapping[LearningStage, frozenset[str]]] = MappingProxyType(
    {
        LearningStage.CATALOG_RESEARCH: frozenset(
            {
                "objective_id",
                "objective_version",
                "pack_id",
                "pack_version",
                "queries_spent",
                "covered_facets",
                "conflicting_facets",
                "missing_facets",
                "selected_snapshot_ids",
            }
        ),
        LearningStage.SOURCE_PACK: frozenset(
            {
                "objective_id",
                "objective_version",
                "activity_id",
                "pack_id",
                "pack_version",
                "pack_status",
                "queries_spent",
                "covered_facets",
                "conflicting_facets",
                "missing_facets",
                "unresolved_facets",
                "version_conflicts",
                "selected_snapshot_ids",
                "limited_acceptance_required",
            }
        ),
        LearningStage.LESSON: frozenset(
            {
                "activity_id",
                "objective_id",
                "objective_version",
                "pack_id",
                "pack_version",
                "pack_status",
                "rubric_id",
                "rubric_version",
                "lesson_version",
                "limited_acceptance_required",
                "citation_alternatives",
            }
        ),
        LearningStage.CURRICULUM: frozenset(
            {
                "plan_version",
                "approved_objective_ids",
                "objective_versions",
                "prerequisite_edges",
                "prerequisite_closure",
                "weekly_capacity_minutes",
                "total_capacity_minutes",
                "uncovered_objectives",
                "section_names",
                "appendix_names",
            }
        ),
    }
)

#: Value kind of every fact name, used to refuse a malformed expectation before a test reads it.
FACT_KINDS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "objective_id": "id",
        "objective_version": "version",
        "activity_id": "id",
        "pack_id": "id",
        "pack_version": "version",
        "pack_status": "status",
        "rubric_id": "id",
        "rubric_version": "text",
        "lesson_version": "version",
        "plan_version": "version",
        "queries_spent": "count",
        "total_capacity_minutes": "count",
        "limited_acceptance_required": "flag",
        "covered_facets": "texts",
        "conflicting_facets": "texts",
        "missing_facets": "texts",
        "unresolved_facets": "texts",
        "version_conflicts": "texts",
        "selected_snapshot_ids": "ids",
        "approved_objective_ids": "ids",
        "section_names": "sections",
        "appendix_names": "appendices",
        "weekly_capacity_minutes": "minutes",
        "objective_versions": "version_map",
        "prerequisite_edges": "edges",
        "prerequisite_closure": "closure",
        "uncovered_objectives": "uncovered",
        "citation_alternatives": "alternatives",
    }
)


class LearningFixtureError(Exception):
    """Raised when a learning fixture document drifts from its documented shape."""


class UnknownStageError(LearningFixtureError):
    """Raised when a case names a stage outside the four the registry defines."""


class UnknownCaseError(LearningFixtureError):
    """Raised when a case has no pinned (case_id, version) expectation to replay."""


@dataclass(frozen=True, slots=True)
class SourceVersion:
    """One frozen source snapshot a case reads.

    Attributes:
        source_id: Canonical `source:<uuid7>` identifier of the snapshot.
        version: Snapshot version the case pins.
    """

    source_id: str
    version: int


@dataclass(frozen=True, slots=True)
class Budget:
    """The acquisition budget a stage case is allowed to spend.

    Attributes:
        max_queries: Public research queries the stage may issue; zero for a reuse or a
            generation stage that reads frozen records only.
        max_bytes: Extracted source bytes the stage may read; zero when it acquires nothing.
    """

    max_queries: int
    max_bytes: int


@dataclass(frozen=True, slots=True)
class PackRef:
    """One exact source-pack version a case pins.

    Attributes:
        pack_id: Canonical `pack:<uuid7>` identifier.
        version: Pack version the case reads.
    """

    pack_id: str
    version: int


@dataclass(frozen=True, slots=True)
class RubricRef:
    """One frozen rubric version a lesson case pins.

    Attributes:
        rubric_id: Canonical `rubric:<slug>` identifier of the benchmark rubric record.
        version: Independent rubric version string the lesson must display.
    """

    rubric_id: str
    version: str


@dataclass(frozen=True, slots=True)
class CitationAlternative:
    """One claim of a lesson body and the passages that may each support it.

    Attributes:
        claim: Claim sentence the lesson states, authored by the fixture.
        span_ids: Passage identifiers that each support the claim; at least one.
    """

    claim: str
    span_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PrerequisiteEdge:
    """One directed prerequisite between two approved objectives.

    Attributes:
        before_objective_id: Objective that must be reached first.
        after_objective_id: Objective that depends on the first one.
    """

    before_objective_id: str
    after_objective_id: str


@dataclass(frozen=True, slots=True)
class CaseExpectation:
    """The pinned outcome a case replays, as `learning-expectations.json` states it.

    Attributes:
        case_id: Registry case identifier this expectation belongs to.
        version: Case version this expectation pins.
        stage: Stage the expectation describes; it must match the case.
        outcome: Observable outcome the stage must report.
        facts: Stage-specific expected facts, already shape-validated.
        limitations: Limitations the outcome must state, in stored order.
        unmeasured: Notes naming what this fixture cannot measure.
    """

    case_id: str
    version: int
    stage: LearningStage
    outcome: StageOutcomeKind
    facts: Mapping[str, object] = field(hash=False)
    limitations: tuple[str, ...] = ()
    unmeasured: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class LearningCase:
    """One frozen learning case and the outcome the fixture expects for it.

    Only the fields a stage uses are set: a research case carries the objective, a pack case adds
    the pack, a lesson case adds the activity, rubric and citation alternatives, and the curriculum
    case carries the approved objectives, prerequisites, capacity and document vocabulary instead
    of one objective.

    Attributes:
        case_id: Stable lowercase case identifier, for example `learning-lesson-001`.
        version: Case version; expectations are keyed by `(case_id, version)`.
        stage: Which of the four stages this case exercises.
        scenario: Frozen evaluations scenario directory the case reads.
        source_versions: Exact source snapshots the case pins, in stored order.
        budget: Acquisition budget the stage may spend.
        expectations: Expectations file the case resolves, relative to the inference directory.
        notes: Reviewer note explaining what the case pins and why.
        expectation: Pinned outcome loaded from the expectations document; `None` only on a
            hand-built case, which `run_scripted_stage` refuses.
        objective_id: Objective the case targets, for the single-objective stages.
        objective_version: Exact objective version the case targets.
        pack: Exact pack version the stage starts from, when it has one.
        activity_id: Activity a lesson case materialises.
        rubric: Rubric version a lesson case displays.
        citation_alternatives: Claims and the passages that may each support them.
        approved_objective_ids: Objectives a curriculum case targets.
        prerequisite_edges: Directed prerequisite edges between approved objectives.
        weekly_capacity_minutes: Approved minutes per week, one entry per week.
        uncovered_objective_ids: Objectives the draft must declare uncovered.
        section_names: The eight curriculum section names, in frozen order.
        appendix_names: The three appendix names, in frozen order.
    """

    case_id: str
    version: int
    stage: LearningStage
    scenario: str
    source_versions: tuple[SourceVersion, ...]
    budget: Budget
    expectations: str
    notes: str
    expectation: CaseExpectation | None = None
    objective_id: str | None = None
    objective_version: int | None = None
    pack: PackRef | None = None
    activity_id: str | None = None
    rubric: RubricRef | None = None
    citation_alternatives: tuple[CitationAlternative, ...] = ()
    approved_objective_ids: tuple[str, ...] = ()
    prerequisite_edges: tuple[PrerequisiteEdge, ...] = ()
    weekly_capacity_minutes: tuple[int, ...] = ()
    uncovered_objective_ids: tuple[str, ...] = ()
    section_names: tuple[str, ...] = ()
    appendix_names: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class StageOutcome:
    """One scripted stage outcome: the facts a later live run is compared against.

    Attributes:
        case_id: Case the outcome replays.
        version: Case version the outcome replays.
        stage: Stage that produced the pinned outcome.
        outcome: Observable outcome from the closed vocabulary.
        facts: Stage-specific expected facts.
        limitations: Limitations the stage must report.
        unmeasured: What this fixture cannot measure, such as live latency.
        recorded_at: Fixed scripted timestamp; no clock is read.
        trace: Fixed fixture identifiers naming the case, outcome and stage.
    """

    case_id: str
    version: int
    stage: LearningStage
    outcome: StageOutcomeKind
    facts: Mapping[str, object] = field(hash=False)
    limitations: tuple[str, ...] = ()
    unmeasured: tuple[str, ...] = ()
    recorded_at: str = FIXTURE_TIMESTAMP
    trace: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _CommonCase:
    """The fields every case shares, read before the stage-specific branch.

    Attributes:
        case_id: Stable case identifier.
        version: Case version.
        stage: Stage the case exercises.
        scenario: Frozen scenario the case reads.
        source_versions: Pinned source snapshots.
        budget: Acquisition budget.
        expectations: Expectations file name.
        notes: Reviewer note.
    """

    case_id: str
    version: int
    stage: LearningStage
    scenario: str
    source_versions: tuple[SourceVersion, ...]
    budget: Budget
    expectations: str
    notes: str


def load_learning_cases(root: Path) -> tuple[LearningCase, ...]:
    """Load and validate the closed learning registry and its expectations.

    The loader reads exactly two files under `<root>/inference/`: the manifest and the single
    expectations document every case resolves. It never opens the scenario corpus, so loading a
    case cannot read source text, an annotation or another fixture.

    Args:
        root: Evaluations root, the directory that holds `inference/` and `scenarios/`.

    Returns:
        Every case in stored order, each carrying its pinned expectation.

    Raises:
        LearningFixtureError: If either document is missing, malformed, not closed, not
            synthetic, not version 1, or if a case and its expectation disagree.
        UnknownStageError: If a case names a stage outside `LearningStage`.
        UnknownCaseError: If a case has no expectation or an expectation has no case.
    """
    directory = root / DIRECTORY_NAME
    manifest = _read_document(directory / MANIFEST_FILENAME, "learning manifest")
    _require_document(manifest, MANIFEST_DOCUMENT, "learning manifest")
    expectations_document = _read_document(
        directory / EXPECTATIONS_FILENAME, "learning expectations"
    )
    _require_document(expectations_document, EXPECTATIONS_DOCUMENT, "learning expectations")
    expectations = _expectation_index(expectations_document)

    entries = _array(manifest["cases"], "learning manifest.cases")
    if not entries:
        raise LearningFixtureError("learning manifest.cases must hold at least one case")
    cases: list[LearningCase] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        where = f"learning manifest.cases[{index}]"
        case = _case_from_document(_object(entry, where), expectations, where)
        if case.case_id in seen:
            raise LearningFixtureError(f"{where} repeats case id {case.case_id!r}")
        seen.add(case.case_id)
        cases.append(case)
    if expectations:
        orphan = ", ".join(f"{case_id} v{version}" for case_id, version in sorted(expectations))
        raise UnknownCaseError(
            f"learning expectations pin no manifest case for {orphan}; an orphan expectation "
            "would be silently ignored, so the registry refuses it"
        )
    return tuple(cases)


def run_scripted_stage(case: LearningCase) -> StageOutcome:
    """Replay one case's pinned outcome without a model, network, clock or database.

    The function is pure: it copies fixture literals from the loaded case, stamps the fixed
    scripted timestamp and the case's fixed trace identifiers, and returns. INF-E03 to INF-E05
    call the real ports here instead and compare their outcomes with the same facts.

    Args:
        case: Loaded case, carrying the expectation its `(case_id, version)` pins.

    Returns:
        The pinned outcome with a fixed timestamp and fixture identifiers.

    Raises:
        UnknownStageError: If the case names a stage this adapter does not implement, or its
            expectation was recorded for another stage.
        UnknownCaseError: If the case carries no expectation, or the expectation belongs to a
            different `(case_id, version)`.
    """
    # A hand-built case can carry a stage string the dataclass annotation does not enforce, so the
    # name is resolved through the enum; an unknown name is a typed refusal rather than a replay.
    try:
        stage = LearningStage(case.stage)
    except ValueError as exc:
        raise UnknownStageError(
            f"case {case.case_id!r} names stage {case.stage!r}; the learning registry implements "
            f"{', '.join(sorted(member.value for member in LearningStage))}"
        ) from exc
    expectation = case.expectation
    if expectation is None:
        raise UnknownCaseError(
            f"case {case.case_id!r} version {case.version!r} carries no pinned expectation; a "
            "scripted stage replays a fixture it loaded, never an invented outcome"
        )
    if expectation.case_id != case.case_id or expectation.version != case.version:
        raise UnknownCaseError(
            f"case {case.case_id!r} version {case.version!r} carries the expectation for "
            f"{expectation.case_id!r} version {expectation.version!r}"
        )
    if expectation.stage is not stage:
        raise UnknownStageError(
            f"case {case.case_id!r} names stage {stage.value!r} but its expectation was recorded "
            f"for {expectation.stage.value!r}"
        )
    return StageOutcome(
        case_id=case.case_id,
        version=case.version,
        stage=stage,
        outcome=expectation.outcome,
        facts=_frozen(expectation.facts),
        limitations=expectation.limitations,
        unmeasured=expectation.unmeasured,
        recorded_at=FIXTURE_TIMESTAMP,
        trace=(
            f"learning-case:{case.case_id}",
            f"learning-outcome:{case.case_id}.v{case.version}",
            f"learning-stage:{stage.value}",
        ),
    )


def assert_no_private_text(outcome: StageOutcome) -> str:
    """Refuse an outcome that carries a URL, an address, a path, a credential or a private field.

    The helper checks the serialised outcome, so a value nested in a fact or a list is covered.
    A test that also holds the frozen corpus can compare the returned text with source passages;
    this module deliberately reads no corpus file and cannot make that comparison itself.

    Args:
        outcome: Scripted stage outcome to inspect.

    Returns:
        The canonical JSON text the helper scanned, for a caller's further comparison.

    Raises:
        LearningFixtureError: If a fact name is a private or provider field, or if any string
            matches a URL, web host, email address, absolute path or credential shape.
    """
    unknown = sorted(set(outcome.facts) - set(FACT_KINDS))
    if unknown:
        raise LearningFixtureError(
            f"outcome {outcome.case_id!r} carries facts the registry does not define: "
            f"{', '.join(unknown)}"
        )
    private = sorted(set(outcome.facts) & PRIVATE_FACT_KEYS)
    if private:
        raise LearningFixtureError(
            f"outcome {outcome.case_id!r} names private or provider fields as facts: "
            f"{', '.join(private)}"
        )
    text = json.dumps(
        {
            "case_id": outcome.case_id,
            "version": outcome.version,
            "stage": outcome.stage.value,
            "outcome": outcome.outcome.value,
            "facts": _plain(outcome.facts),
            "limitations": list(outcome.limitations),
            "unmeasured": list(outcome.unmeasured),
            "recorded_at": outcome.recorded_at,
            "trace": list(outcome.trace),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    for description, pattern in PRIVATE_TEXT_PATTERNS:
        match = pattern.search(text)
        if match is not None:
            raise LearningFixtureError(
                f"outcome {outcome.case_id!r} carries {description} at {match.group(0)!r}; a "
                "synthetic learning case holds identifiers and labels, never content or secrets"
            )
    return text


def _case_from_document(
    raw: Mapping[str, object],
    expectations: dict[tuple[str, int], CaseExpectation],
    where: str,
) -> LearningCase:
    """Read one manifest case and dispatch on its stage.

    Args:
        raw: One case object from the manifest.
        expectations: Pinned expectations still unclaimed, keyed by `(case_id, version)`; the
            matching entry is removed so an orphan can be reported.
        where: Location string used in error messages.

    Returns:
        The case with its expectation attached.

    Raises:
        LearningFixtureError: If the case is malformed or its expectation was recorded for
            another stage.
        UnknownStageError: If the case names a stage outside the four stages.
        UnknownCaseError: If no expectation pins this `(case_id, version)`.
    """
    stage = _stage(raw.get("stage"), f"{where}.stage")
    _require_keys(raw, STAGE_CASE_KEYS[stage], where)
    common = _common_case(raw, stage, where)
    expectation = expectations.pop((common.case_id, common.version), None)
    if expectation is None:
        raise UnknownCaseError(
            f"{where} ({common.case_id} v{common.version}) has no pinned expectation in "
            f"{EXPECTATIONS_FILENAME}"
        )
    if expectation.stage is not stage:
        raise UnknownStageError(
            f"{where} names stage {stage.value!r} but its expectation is recorded for "
            f"{expectation.stage.value!r}"
        )
    # Each branch reads only the keys its stage declares; the exact key set above already
    # refused a case that carries another stage's pins, so no branch can see a stray field.
    if stage is LearningStage.CATALOG_RESEARCH:
        return _research_case(common, expectation, raw, where)
    if stage is LearningStage.SOURCE_PACK:
        return _source_pack_case(common, expectation, raw, where)
    if stage is LearningStage.LESSON:
        return _lesson_case(common, expectation, raw, where)
    return _curriculum_case(common, expectation, raw, where)


def _common_case(raw: Mapping[str, object], stage: LearningStage, where: str) -> _CommonCase:
    """Read the manifest fields every case declares.

    Args:
        raw: One case object from the manifest.
        stage: Stage already read from the case.
        where: Location string used in error messages.

    Returns:
        The common fields every case shares.

    Raises:
        LearningFixtureError: If a shared field is malformed.
    """
    return _CommonCase(
        case_id=_case_id(raw["case_id"], f"{where}.case_id"),
        version=_version(raw["version"], f"{where}.version"),
        stage=stage,
        scenario=_text(raw["scenario"], f"{where}.scenario"),
        source_versions=_source_versions(raw["source_versions"], f"{where}.source_versions"),
        budget=_budget(raw["budget"], f"{where}.budget"),
        expectations=_fixture_name(raw["expectations"], f"{where}.expectations"),
        notes=_text(raw["notes"], f"{where}.notes"),
    )


def _research_case(
    common: _CommonCase, expectation: CaseExpectation, raw: Mapping[str, object], where: str
) -> LearningCase:
    """Build a catalog-research case from its objective pins.

    Args:
        common: Fields every case shares.
        expectation: Pinned outcome for this `(case_id, version)`.
        raw: The case object, which also carries the objective pins.
        where: Location string used in error messages.

    Returns:
        The research case with its expectation attached.
    """
    return LearningCase(
        case_id=common.case_id,
        version=common.version,
        stage=common.stage,
        scenario=common.scenario,
        source_versions=common.source_versions,
        budget=common.budget,
        expectations=common.expectations,
        notes=common.notes,
        expectation=expectation,
        objective_id=_identifier(raw["objective_id"], f"{where}.objective_id"),
        objective_version=_version(raw["objective_version"], f"{where}.objective_version"),
    )


def _source_pack_case(
    common: _CommonCase, expectation: CaseExpectation, raw: Mapping[str, object], where: str
) -> LearningCase:
    """Build a source-pack case from its objective and pack pins.

    Args:
        common: Fields every case shares.
        expectation: Pinned outcome for this `(case_id, version)`.
        raw: The case object, which also carries the objective and pack pins.
        where: Location string used in error messages.

    Returns:
        The pack case with its expectation attached.
    """
    return LearningCase(
        case_id=common.case_id,
        version=common.version,
        stage=common.stage,
        scenario=common.scenario,
        source_versions=common.source_versions,
        budget=common.budget,
        expectations=common.expectations,
        notes=common.notes,
        expectation=expectation,
        objective_id=_identifier(raw["objective_id"], f"{where}.objective_id"),
        objective_version=_version(raw["objective_version"], f"{where}.objective_version"),
        pack=_pack(raw["pack"], f"{where}.pack"),
    )


def _lesson_case(
    common: _CommonCase, expectation: CaseExpectation, raw: Mapping[str, object], where: str
) -> LearningCase:
    """Build a lesson case from its pack, activity, rubric and citation pins.

    Args:
        common: Fields every case shares.
        expectation: Pinned outcome for this `(case_id, version)`.
        raw: The case object, which also carries the lesson pins.
        where: Location string used in error messages.

    Returns:
        The lesson case with its expectation attached.
    """
    return LearningCase(
        case_id=common.case_id,
        version=common.version,
        stage=common.stage,
        scenario=common.scenario,
        source_versions=common.source_versions,
        budget=common.budget,
        expectations=common.expectations,
        notes=common.notes,
        expectation=expectation,
        objective_id=_identifier(raw["objective_id"], f"{where}.objective_id"),
        objective_version=_version(raw["objective_version"], f"{where}.objective_version"),
        pack=_pack(raw["pack"], f"{where}.pack"),
        activity_id=_identifier(raw["activity_id"], f"{where}.activity_id"),
        rubric=_rubric(raw["rubric"], f"{where}.rubric"),
        citation_alternatives=_citation_alternatives(
            raw["citation_alternatives"], f"{where}.citation_alternatives"
        ),
    )


def _curriculum_case(
    common: _CommonCase, expectation: CaseExpectation, raw: Mapping[str, object], where: str
) -> LearningCase:
    """Build a curriculum case from its objectives, prerequisites, capacity and vocabulary.

    Args:
        common: Fields every case shares.
        expectation: Pinned outcome for this `(case_id, version)`.
        raw: The case object, which also carries the curriculum pins.
        where: Location string used in error messages.

    Returns:
        The curriculum case with its expectation attached.
    """
    approved = _identifiers(raw["approved_objective_ids"], f"{where}.approved_objective_ids")
    uncovered = _identifiers(raw["uncovered_objective_ids"], f"{where}.uncovered_objective_ids")
    stray = sorted(set(uncovered) - set(approved))
    if stray:
        raise LearningFixtureError(
            f"{where}.uncovered_objective_ids names objectives it does not approve: "
            f"{', '.join(stray)}"
        )
    return LearningCase(
        case_id=common.case_id,
        version=common.version,
        stage=common.stage,
        scenario=common.scenario,
        source_versions=common.source_versions,
        budget=common.budget,
        expectations=common.expectations,
        notes=common.notes,
        expectation=expectation,
        approved_objective_ids=approved,
        prerequisite_edges=_edges(raw["prerequisite_edges"], f"{where}.prerequisite_edges"),
        weekly_capacity_minutes=_minutes(
            raw["weekly_capacity_minutes"], f"{where}.weekly_capacity_minutes"
        ),
        uncovered_objective_ids=uncovered,
        section_names=_section_names(raw["section_names"], f"{where}.section_names"),
        appendix_names=_appendix_names(raw["appendix_names"], f"{where}.appendix_names"),
    )


def _expectation_index(document: Mapping[str, object]) -> dict[tuple[str, int], CaseExpectation]:
    """Index the expectations document by `(case_id, version)`.

    Args:
        document: Parsed expectations document.

    Returns:
        One expectation per case and version.

    Raises:
        LearningFixtureError: If an entry is malformed or repeats a `(case_id, version)` pair.
    """
    entries = _array(document["cases"], "learning expectations.cases")
    if not entries:
        raise LearningFixtureError("learning expectations.cases must hold at least one entry")
    index: dict[tuple[str, int], CaseExpectation] = {}
    for position, entry in enumerate(entries):
        where = f"learning expectations.cases[{position}]"
        expectation = _expectation(_object(entry, where), where)
        key = (expectation.case_id, expectation.version)
        if key in index:
            raise LearningFixtureError(
                f"{where} repeats the expectation for {expectation.case_id!r} "
                f"version {expectation.version}"
            )
        index[key] = expectation
    return index


def _expectation(raw: Mapping[str, object], where: str) -> CaseExpectation:
    """Read one pinned expectation and validate its facts.

    Args:
        raw: One expectations entry.
        where: Location string used in error messages.

    Returns:
        The validated expectation.

    Raises:
        LearningFixtureError: If a key, an outcome or a fact is outside the closed shape.
        UnknownStageError: If the entry names an unknown stage.
    """
    _require_keys(raw, EXPECTATION_KEYS, where)
    stage = _stage(raw["stage"], f"{where}.stage")
    case_id = _case_id(raw["case_id"], f"{where}.case_id")
    version = _version(raw["version"], f"{where}.version")
    outcome = _outcome(raw["outcome"], stage, f"{where}.outcome")
    facts = _facts(raw["facts"], stage, f"{where}.facts")
    return CaseExpectation(
        case_id=case_id,
        version=version,
        stage=stage,
        outcome=outcome,
        facts=facts,
        limitations=_texts(raw["limitations"], f"{where}.limitations"),
        unmeasured=_texts(raw["unmeasured"], f"{where}.unmeasured"),
    )


def _facts(value: object, stage: LearningStage, where: str) -> Mapping[str, object]:
    """Validate one stage's expected facts against the closed key and value shapes.

    Args:
        value: Raw `facts` value from an expectations entry.
        stage: Stage whose fact keys apply.
        where: Location string used in error messages.

    Returns:
        An immutable copy of the validated facts.

    Raises:
        LearningFixtureError: If a key or a value is outside the documented shape.
    """
    document = _object(value, where)
    _require_keys(document, STAGE_FACT_KEYS[stage], where)
    for key, item in document.items():
        _check_fact(key, item, f"{where}.{key}")
    return _frozen(document)


def _check_fact(key: str, value: object, where: str) -> None:
    """Check one fact value against the kind its name declares.

    Args:
        key: Fact name.
        value: Raw value.
        where: Location string used in error messages.

    Raises:
        LearningFixtureError: If the fact has no declared kind or its value has the wrong shape.
    """
    kind = FACT_KINDS.get(key)
    if kind is None:
        raise LearningFixtureError(f"{where} has no declared kind for fact {key!r}")
    match kind:
        case "id":
            _identifier(value, where)
        case "version":
            _version(value, where)
        case "count":
            _integer(value, where, minimum=0)
        case "flag":
            _boolean(value, where)
        case "text":
            _text(value, where)
        case "status":
            _status(value, where)
        case "texts":
            _texts(value, where)
        case "ids":
            _identifiers(value, where)
        case "minutes":
            _minutes(value, where)
        case "sections":
            _section_names(value, where)
        case "appendices":
            _appendix_names(value, where)
        case "version_map":
            _version_map(value, where)
        case "edges":
            _edges(value, where)
        case "closure":
            _closure(value, where)
        case "uncovered":
            _uncovered(value, where)
        case "alternatives":
            _nested_alternatives(value, where)
        case _:
            raise LearningFixtureError(f"{where} declares unknown fact kind {kind!r}")


def _source_versions(value: object, where: str) -> tuple[SourceVersion, ...]:
    """Read the pinned source snapshots of a case.

    Args:
        value: Raw `source_versions` array.
        where: Location string used in error messages.

    Returns:
        One `SourceVersion` per entry, in stored order.

    Raises:
        LearningFixtureError: If an entry is malformed, a version is zero or an id repeats.
    """
    versions: list[SourceVersion] = []
    for index, entry in enumerate(_array(value, where)):
        entry_where = f"{where}[{index}]"
        document = _object(entry, entry_where)
        _require_keys(document, PAIR_KEYS, entry_where)
        versions.append(
            SourceVersion(
                source_id=_identifier(document["source_id"], f"{entry_where}.source_id"),
                version=_version(document["version"], f"{entry_where}.version"),
            )
        )
    _refuse_duplicates([version.source_id for version in versions], where)
    if not versions:
        raise LearningFixtureError(f"{where} must pin at least one source snapshot")
    return tuple(versions)


def _budget(value: object, where: str) -> Budget:
    """Read a stage case's acquisition budget.

    Args:
        value: Raw `budget` object.
        where: Location string used in error messages.

    Returns:
        The budget, both amounts non-negative.

    Raises:
        LearningFixtureError: If a key is unknown or an amount is negative.
    """
    document = _object(value, where)
    _require_keys(document, BUDGET_KEYS, where)
    return Budget(
        max_queries=_integer(document["max_queries"], f"{where}.max_queries", minimum=0),
        max_bytes=_integer(document["max_bytes"], f"{where}.max_bytes", minimum=0),
    )


def _pack(value: object, where: str) -> PackRef:
    """Read one exact pack reference.

    Args:
        value: Raw `pack` object.
        where: Location string used in error messages.

    Returns:
        The pack identifier and version.

    Raises:
        LearningFixtureError: If the object is malformed.
    """
    document = _object(value, where)
    _require_keys(document, PACK_KEYS, where)
    return PackRef(
        pack_id=_identifier(document["pack_id"], f"{where}.pack_id"),
        version=_version(document["version"], f"{where}.version"),
    )


def _rubric(value: object, where: str) -> RubricRef:
    """Read one frozen rubric reference.

    Args:
        value: Raw `rubric` object.
        where: Location string used in error messages.

    Returns:
        The rubric identifier and version string.

    Raises:
        LearningFixtureError: If the object is malformed.
    """
    document = _object(value, where)
    _require_keys(document, RUBRIC_KEYS, where)
    return RubricRef(
        rubric_id=_identifier(document["rubric_id"], f"{where}.rubric_id"),
        version=_text(document["version"], f"{where}.version"),
    )


def _citation_alternatives(value: object, where: str) -> tuple[CitationAlternative, ...]:
    """Read a lesson case's claims and their acceptable passages.

    Args:
        value: Raw `citation_alternatives` array.
        where: Location string used in error messages.

    Returns:
        One `CitationAlternative` per claim, in stored order.

    Raises:
        LearningFixtureError: If a claim is malformed or names no passage.
    """
    alternatives: list[CitationAlternative] = []
    for index, entry in enumerate(_array(value, where)):
        entry_where = f"{where}[{index}]"
        document = _object(entry, entry_where)
        _require_keys(document, CLAIM_KEYS, entry_where)
        span_ids = _identifiers(document["span_ids"], f"{entry_where}.span_ids")
        alternatives.append(
            CitationAlternative(
                claim=_text(document["claim"], f"{entry_where}.claim"),
                span_ids=span_ids,
            )
        )
    if not alternatives:
        raise LearningFixtureError(f"{where} must pin at least one citation alternative")
    return tuple(alternatives)


def _edges(value: object, where: str) -> tuple[PrerequisiteEdge, ...]:
    """Read a curriculum case's prerequisite edges.

    Args:
        value: Raw array of edge objects.
        where: Location string used in error messages.

    Returns:
        One edge per entry, in stored order.

    Raises:
        LearningFixtureError: If an edge is malformed.
    """
    edges: list[PrerequisiteEdge] = []
    for index, entry in enumerate(_array(value, where)):
        entry_where = f"{where}[{index}]"
        document = _object(entry, entry_where)
        _require_keys(document, EDGE_KEYS, entry_where)
        edges.append(
            PrerequisiteEdge(
                before_objective_id=_identifier(
                    document["before_objective_id"], f"{entry_where}.before_objective_id"
                ),
                after_objective_id=_identifier(
                    document["after_objective_id"], f"{entry_where}.after_objective_id"
                ),
            )
        )
    return tuple(edges)


def _uncovered(value: object, where: str) -> tuple[Mapping[str, object], ...]:
    """Validate the curriculum case's uncovered objectives and their reasons.

    Args:
        value: Raw array of uncovered-objective objects.
        where: Location string used in error messages.

    Returns:
        One validated object per uncovered objective.

    Raises:
        LearningFixtureError: If an entry is malformed or an objective repeats.
    """
    entries: list[Mapping[str, object]] = []
    for index, entry in enumerate(_array(value, where)):
        entry_where = f"{where}[{index}]"
        document = _object(entry, entry_where)
        _require_keys(document, UNCOVERED_KEYS, entry_where)
        entries.append(
            {
                "objective_id": _identifier(
                    document["objective_id"], f"{entry_where}.objective_id"
                ),
                "reason": _text(document["reason"], f"{entry_where}.reason"),
            }
        )
    _refuse_duplicates([str(entry["objective_id"]) for entry in entries], where)
    return tuple(MappingProxyType(entry) for entry in entries)


def _nested_alternatives(value: object, where: str) -> tuple[Mapping[str, object], ...]:
    """Validate the lesson facts' claims and exact passage spans.

    Args:
        value: Raw `citation_alternatives` fact.
        where: Location string used in error messages.

    Returns:
        One validated claim object per entry, each with at least one alternative span.

    Raises:
        LearningFixtureError: If a claim, a span or a span identifier is malformed.
    """
    entries: list[Mapping[str, object]] = []
    for index, entry in enumerate(_array(value, where)):
        entry_where = f"{where}[{index}]"
        document = _object(entry, entry_where)
        _require_keys(document, frozenset({"claim", "alternatives"}), entry_where)
        spans = _span_entries(document["alternatives"], f"{entry_where}.alternatives")
        entries.append(
            MappingProxyType(
                {
                    "claim": _text(document["claim"], f"{entry_where}.claim"),
                    "alternatives": spans,
                }
            )
        )
    if not entries:
        raise LearningFixtureError(f"{where} must pin at least one claim")
    return tuple(entries)


def _span_entries(value: object, where: str) -> tuple[Mapping[str, object], ...]:
    """Validate one claim's exact passage spans.

    Args:
        value: Raw array of span objects.
        where: Location string used in error messages.

    Returns:
        One validated span object per entry.

    Raises:
        LearningFixtureError: If a span is malformed, unordered or names no identifier.
    """
    spans: list[Mapping[str, object]] = []
    for index, entry in enumerate(_array(value, where)):
        entry_where = f"{where}[{index}]"
        document = _object(entry, entry_where)
        _require_keys(document, SPAN_KEYS, entry_where)
        start = _integer(document["start"], f"{entry_where}.start", minimum=0)
        end = _integer(document["end"], f"{entry_where}.end", minimum=0)
        if end <= start:
            raise LearningFixtureError(
                f"{entry_where} states span {start}:{end}; an exclusive end must exceed its start"
            )
        spans.append(
            MappingProxyType(
                {
                    "span_id": _identifier(document["span_id"], f"{entry_where}.span_id"),
                    "snapshot_id": _identifier(
                        document["snapshot_id"], f"{entry_where}.snapshot_id"
                    ),
                    "start": start,
                    "end": end,
                    "locator": _text(document["locator"], f"{entry_where}.locator"),
                }
            )
        )
    _refuse_duplicates([str(span["span_id"]) for span in spans], where)
    if not spans:
        raise LearningFixtureError(f"{where} must pin at least one acceptable passage")
    return tuple(spans)


def _version_map(value: object, where: str) -> Mapping[str, object]:
    """Validate an objective-to-version map.

    Args:
        value: Raw object of objective identifiers to versions.
        where: Location string used in error messages.

    Returns:
        An immutable copy of the validated map.

    Raises:
        LearningFixtureError: If a key is not an identifier or a version is not positive.
    """
    document = _object(value, where)
    for key, item in document.items():
        _identifier(key, f"{where} key")
        _version(item, f"{where}.{key}")
    return MappingProxyType(dict(document))


def _closure(value: object, where: str) -> Mapping[str, object]:
    """Validate an objective-to-prerequisite-closure map.

    Args:
        value: Raw object of objective identifiers to identifier arrays.
        where: Location string used in error messages.

    Returns:
        An immutable copy of the validated map.

    Raises:
        LearningFixtureError: If a key or a listed prerequisite is malformed.
    """
    document = _object(value, where)
    for key, item in document.items():
        _identifier(key, f"{where} key")
        _identifier_list(item, f"{where}.{key}")
    return MappingProxyType(dict(document))


def _status(value: object, where: str) -> str:
    """Read a pack status name from the engine's closed vocabulary.

    Args:
        value: Raw status.
        where: Location string used in error messages.

    Returns:
        The status name.

    Raises:
        LearningFixtureError: If the name is not `ready`, `limited` or `blocked`.
    """
    status = _text(value, where)
    if status not in {"ready", "limited", "blocked"}:
        raise LearningFixtureError(
            f"{where} names pack status {status!r}; the fixture vocabulary is ready, limited, "
            "blocked"
        )
    return status


def _stage(value: object, where: str) -> LearningStage:
    """Read one learning stage.

    Args:
        value: Raw stage name.
        where: Location string used in error messages.

    Returns:
        The matching stage member.

    Raises:
        UnknownStageError: If the name is outside the four stages.
    """
    name = _text(value, where)
    try:
        return LearningStage(name)
    except ValueError as exc:
        raise UnknownStageError(
            f"{where} names stage {name!r}; the learning registry implements "
            f"{', '.join(sorted(member.value for member in LearningStage))}"
        ) from exc


def _outcome(value: object, stage: LearningStage, where: str) -> StageOutcomeKind:
    """Read one observable outcome and require it to belong to the stage.

    Args:
        value: Raw outcome name.
        stage: Stage the expectation describes.
        where: Location string used in error messages.

    Returns:
        The matching outcome member.

    Raises:
        LearningFixtureError: If the outcome is unknown or not one the stage can report.
    """
    name = _text(value, where)
    try:
        outcome = StageOutcomeKind(name)
    except ValueError as exc:
        raise LearningFixtureError(
            f"{where} names outcome {name!r}; the fixture vocabulary is "
            f"{', '.join(sorted(member.value for member in StageOutcomeKind))}"
        ) from exc
    if outcome not in STAGE_OUTCOMES[stage]:
        raise LearningFixtureError(
            f"{where} reports {outcome.value!r} for stage {stage.value!r}; that stage reports "
            f"{', '.join(sorted(member.value for member in STAGE_OUTCOMES[stage]))}"
        )
    return outcome


def _require_document(document: Mapping[str, object], name: str, what: str) -> None:
    """Require a fixture document's closed envelope.

    Args:
        document: Parsed document.
        name: Exact `document` value the file must declare.
        what: Document description used in error messages.

    Raises:
        LearningFixtureError: If the document is not closed, not synthetic, not version 1 or
            carries a timestamp without a timezone.
    """
    _require_keys(document, DOCUMENT_KEYS, what)
    if _text(document["document"], f"{what}.document") != name:
        raise LearningFixtureError(f"{what} must declare document {name!r}")
    if _integer(document["schema_version"], f"{what}.schema_version", minimum=1) != SCHEMA_VERSION:
        raise LearningFixtureError(f"{what} must declare schema_version {SCHEMA_VERSION}")
    if document["synthetic"] is not True:
        raise LearningFixtureError(f"{what} must declare synthetic true; no real data belongs here")
    created_at = _text(document["created_at"], f"{what}.created_at")
    if TIMESTAMP_PATTERN.fullmatch(created_at) is None:
        raise LearningFixtureError(
            f"{what}.created_at must be an RFC 3339 date-time with a timezone"
        )
    _text(document["notes"], f"{what}.notes")


def _require_keys(document: Mapping[str, object], allowed: frozenset[str], where: str) -> None:
    """Require a document's key set to equal the declared one.

    Args:
        document: Parsed object.
        allowed: Exact key set the document may carry.
        where: Location string used in error messages.

    Raises:
        LearningFixtureError: If a key is missing or unknown, naming every offending key.
    """
    missing = sorted(allowed - document.keys())
    unknown = sorted(document.keys() - allowed)
    if missing or unknown:
        parts: list[str] = []
        if missing:
            parts.append(f"missing {', '.join(missing)}")
        if unknown:
            parts.append(f"unknown {', '.join(unknown)}")
        raise LearningFixtureError(f"{where} has {'; '.join(parts)}")


def _read_document(path: Path, what: str) -> Mapping[str, object]:
    """Read one JSON object from the inference fixture directory.

    Args:
        path: File to read.
        what: Document description used in error messages.

    Returns:
        The parsed object.

    Raises:
        LearningFixtureError: If the file is absent, is not UTF-8 JSON, or is not an object.
    """
    if not path.is_file():
        raise LearningFixtureError(f"{what} is missing at {path.name} in {path.parent.name}")
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise LearningFixtureError(f"{what} at {path.name} is not valid JSON: {exc}") from exc
    return _object(parsed, what)


def _object(value: object, where: str) -> dict[str, object]:
    """Require a JSON object with string keys.

    Args:
        value: Raw value.
        where: Location string used in error messages.

    Returns:
        The value as a string-keyed dictionary.

    Raises:
        LearningFixtureError: If the value is not an object or carries a non-string key.
    """
    if not isinstance(value, dict):
        raise LearningFixtureError(f"{where} must be a JSON object")
    entries = cast("Mapping[object, object]", value)
    document: dict[str, object] = {}
    for key, item in entries.items():
        if not isinstance(key, str):
            raise LearningFixtureError(f"{where} must use string keys")
        document[key] = item
    return document


def _array(value: object, where: str) -> list[object]:
    """Require a JSON array.

    Args:
        value: Raw value.
        where: Location string used in error messages.

    Returns:
        The value as a list.

    Raises:
        LearningFixtureError: If the value is not an array.
    """
    if not isinstance(value, list):
        raise LearningFixtureError(f"{where} must be a JSON array")
    items: list[object] = list(cast("Sequence[object]", value))
    return items


def _text(value: object, where: str) -> str:
    """Require a non-empty, already-stripped string.

    Args:
        value: Raw value.
        where: Location string used in error messages.

    Returns:
        The string.

    Raises:
        LearningFixtureError: If the value is not a non-empty string or has stray whitespace.
    """
    if not isinstance(value, str) or not value or value != value.strip():
        raise LearningFixtureError(f"{where} must be a non-empty string without stray whitespace")
    return value


def _texts(value: object, where: str) -> tuple[str, ...]:
    """Require an array of non-empty strings, allowing an empty array.

    Args:
        value: Raw array.
        where: Location string used in error messages.

    Returns:
        The strings in stored order.

    Raises:
        LearningFixtureError: If the value is not an array or an entry is not a string.
    """
    return tuple(
        _text(item, f"{where}[{index}]") for index, item in enumerate(_array(value, where))
    )


def _identifier(value: object, where: str) -> str:
    """Require a canonical `kind:value` identifier.

    Args:
        value: Raw value.
        where: Location string used in error messages.

    Returns:
        The identifier string.

    Raises:
        LearningFixtureError: If the value is not an identifier.
    """
    text = _text(value, where)
    if IDENTIFIER_PATTERN.fullmatch(text) is None:
        raise LearningFixtureError(
            f"{where} must be a canonical kind:value identifier, got {text!r}"
        )
    return text


def _identifiers(value: object, where: str) -> tuple[str, ...]:
    """Require a non-empty array of unique canonical identifiers.

    Args:
        value: Raw array.
        where: Location string used in error messages.

    Returns:
        The identifiers in stored order.

    Raises:
        LearningFixtureError: If the array is empty, an entry is malformed or an identifier repeats.
    """
    identifiers = _identifier_list(value, where)
    if not identifiers:
        raise LearningFixtureError(f"{where} must name at least one identifier")
    return identifiers


def _identifier_list(value: object, where: str) -> tuple[str, ...]:
    """Require an array of unique canonical identifiers, allowing an empty array.

    A prerequisite closure is empty for an objective with no prerequisite, so this helper is the
    one an empty ordered list of identifiers may use.

    Args:
        value: Raw array.
        where: Location string used in error messages.

    Returns:
        The identifiers in stored order.

    Raises:
        LearningFixtureError: If an entry is malformed or an identifier repeats.
    """
    identifiers = tuple(
        _identifier(item, f"{where}[{index}]") for index, item in enumerate(_array(value, where))
    )
    _refuse_duplicates(list(identifiers), where)
    return identifiers


def _integer(value: object, where: str, *, minimum: int) -> int:
    """Require an integer at or above a minimum.

    Args:
        value: Raw value.
        where: Location string used in error messages.
        minimum: Smallest accepted value, inclusive.

    Returns:
        The integer.

    Raises:
        LearningFixtureError: If the value is not an integer or is below the minimum.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise LearningFixtureError(f"{where} must be an integer")
    if value < minimum:
        raise LearningFixtureError(f"{where} must be at least {minimum}, got {value}")
    return value


def _version(value: object, where: str) -> int:
    """Require a positive record version.

    Args:
        value: Raw value.
        where: Location string used in error messages.

    Returns:
        The version number.

    Raises:
        LearningFixtureError: If the value is not a positive integer.
    """
    return _integer(value, where, minimum=1)


def _boolean(value: object, where: str) -> bool:
    """Require a JSON boolean.

    Args:
        value: Raw value.
        where: Location string used in error messages.

    Returns:
        The boolean.

    Raises:
        LearningFixtureError: If the value is not a boolean.
    """
    if not isinstance(value, bool):
        raise LearningFixtureError(f"{where} must be a boolean")
    return value


def _case_id(value: object, where: str) -> str:
    """Require a stable lowercase case identifier.

    Args:
        value: Raw value.
        where: Location string used in error messages.

    Returns:
        The identifier.

    Raises:
        LearningFixtureError: If the value does not match the case-id pattern.
    """
    identifier = _text(value, where)
    if CASE_ID_PATTERN.fullmatch(identifier) is None:
        raise LearningFixtureError(f"{where} must be a lowercase slug such as learning-lesson-001")
    return identifier


def _fixture_name(value: object, where: str) -> str:
    """Require a bare fixture file name that resolves inside the inference directory.

    Args:
        value: Raw value.
        where: Location string used in error messages.

    Returns:
        The bare file name.

    Raises:
        LearningFixtureError: If the value is an absolute path, carries a separator, or names
            another file than the one expectations document.
    """
    name = _text(value, where)
    if "/" in name or "\\" in name or name in {".", ".."}:
        raise LearningFixtureError(f"{where} must be a bare file name inside {DIRECTORY_NAME}/")
    if name != EXPECTATIONS_FILENAME:
        raise LearningFixtureError(
            f"{where} names {name!r}; this registry resolves one expectations document named "
            f"{EXPECTATIONS_FILENAME}"
        )
    return name


def _minutes(value: object, where: str) -> tuple[int, ...]:
    """Require a non-empty array of positive minute counts.

    Args:
        value: Raw array.
        where: Location string used in error messages.

    Returns:
        The minutes in week order.

    Raises:
        LearningFixtureError: If the array is empty or an entry is not a positive integer.
    """
    minutes = tuple(
        _integer(item, f"{where}[{index}]", minimum=1)
        for index, item in enumerate(_array(value, where))
    )
    if not minutes:
        raise LearningFixtureError(f"{where} must state at least one week of capacity")
    return minutes


def _section_names(value: object, where: str) -> tuple[str, ...]:
    """Require the eight curriculum section names in order.

    Args:
        value: Raw array.
        where: Location string used in error messages.

    Returns:
        The eight names.

    Raises:
        LearningFixtureError: If the array is not exactly eight distinct names.
    """
    names = _texts(value, where)
    if len(names) != SECTION_COUNT:
        raise LearningFixtureError(
            f"{where} must name exactly {SECTION_COUNT} sections, got {len(names)}"
        )
    _refuse_duplicates(list(names), where)
    return names


def _appendix_names(value: object, where: str) -> tuple[str, ...]:
    """Require the three curriculum appendix names in order.

    Args:
        value: Raw array.
        where: Location string used in error messages.

    Returns:
        The three names.

    Raises:
        LearningFixtureError: If the array is not exactly three distinct names.
    """
    names = _texts(value, where)
    if len(names) != APPENDIX_COUNT:
        raise LearningFixtureError(
            f"{where} must name exactly {APPENDIX_COUNT} appendices, got {len(names)}"
        )
    _refuse_duplicates(list(names), where)
    return names


def _refuse_duplicates(values: list[str], where: str) -> None:
    """Refuse a repeated value in an ordered fixture list.

    Args:
        values: Values in stored order.
        where: Location string used in error messages.

    Raises:
        LearningFixtureError: If any value repeats, naming it.
    """
    seen: set[str] = set()
    repeated: set[str] = set()
    for value in values:
        if value in seen:
            repeated.add(value)
        seen.add(value)
    if repeated:
        raise LearningFixtureError(
            f"{where} repeats {', '.join(sorted(repeated))}; a pinned list names each entry once"
        )


def _frozen(document: Mapping[str, object]) -> Mapping[str, object]:
    """Return an immutable top-level view of a validated fact mapping.

    Args:
        document: Validated facts.

    Returns:
        A read-only mapping over a fresh copy, so a caller cannot mutate the loaded case.
    """
    return MappingProxyType(dict(document))


def _plain(value: object) -> object:
    """Convert a fixture value into a JSON-serialisable copy.

    Args:
        value: Fact, list or scalar from a validated outcome.

    Returns:
        The same value as dictionaries and lists, with tuples as lists.
    """
    if isinstance(value, Mapping):
        entries = cast("Mapping[object, object]", value)
        return {str(key): _plain(item) for key, item in entries.items()}
    if isinstance(value, (list, tuple)):
        sequence = cast("Sequence[object]", value)
        return [_plain(item) for item in sequence]
    return value
