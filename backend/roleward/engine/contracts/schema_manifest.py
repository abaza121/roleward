"""Authoritative list of committed JSON Schema artefacts and their deterministic rendering.

`SCHEMA_SETS` is the only source of truth for what `roleward.dev export-schemas` writes and what the
drift test compares, so a model or enum cannot be silently left out of the committed set. Every set
has its own directory and manifest: `schema/v1/` holds the frozen v1 contracts, `schema/v2/` holds
the additive contracts the F-03 claim event published beside them, `schema/v3/` holds the additive
I2–I4 contracts plan §7.1 froze, `schema/v4/` holds the additive I5 goal-layer contracts, and
`schema/v5/` holds the gap record's version-3 document. The rendering is byte-deterministic: sorted
keys, two-space indent, UTF-8 and exactly one trailing newline. `schema_drift` reports missing,
stale and unexpected files without writing anything, while `write_schema_set` is the only function
that touches a generated directory.

v1 is frozen rather than regenerated. Publishing v2 or v3 added a directory and a manifest entry and
never rewrote a committed v1 byte, so an existing v1 document keeps decoding exactly as before; a
v2 or v3 record is reached only by a consumer that opts in by name, because no later grammar is
substituted into a v1 schema. `CONTRACT_SCHEMA_VERSION` stays 1 because the I2–I4 records are new
documents at the shared version, not a re-spelling of a published one.

The third set is a *publication set*, not a new wire version. Plan §7.1 froze the I2–I4 planning,
notebook, assessment, export, live-spend and deletion models as new documents "under new schema
names", and the addendum allowed no change to a committed `schema/v2/` document either. They
therefore publish in their own `schema/v3/` directory while every model still declares the unchanged
`CONTRACT_SCHEMA_VERSION` of 1; `I2_I4_SET_VERSION` is that directory's ordinal, and a v1 or v2
reader never sees these files unless it asks for one.

The fourth set follows the same rule for the I5 goal layer (D-33). Plan §7.1 froze the skill
profile, the goal and its targets, the derived path, the goal gap and the two reviewed catalogues as
new documents, so they publish in `schema/v4/` while every one of them still declares
`CONTRACT_SCHEMA_VERSION`; `I5_SET_VERSION` is that directory's ordinal. Publishing it added a
directory and a manifest entry and moved no v1, v2 or v3 byte, which is what the drift gate proves
rather than assumes.

The error vocabulary is the one contract published under two spellings. `schema/v1/ErrorCode.json`
is rendered from `V1_ERROR_CODES`, the frozen fourteen-value grammar the v1 set published, not from
the live `ErrorCode`; the live vocabulary is v2's `schema/v2/ErrorCodeV2.json`, named by
`CONTRACT_FILE_NAME_OVERRIDES` so the live class keeps its own name while the two version sets still
share no file name. A v1 reader therefore sees exactly the codes it always saw, and a v2 reader opts
in to the two transport codes CP9 added.

A contract that is published but can no longer be re-rendered is frozen as a whole document.
`schema/v1/GapRecord.json` and `schema/v2/GapAnalysis.json` both embed the closed
gap-classification vocabulary, and ADR-017 decision 2 widens that vocabulary with a sixth member
while the gap record moves to wire version 3. Re-rendering either file would rewrite a published
version's grammar, and deleting either would take away a version stored rows still declare, so each
is pinned as a `FrozenSchemaDocument` carrying the SHA-256 it published: the drift check proves the
committed bytes are still those bytes, and the writer refuses to regenerate or remove them. The
live grammar publishes only in `schema/v5/GapAnalysis.json`.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Final, Literal

from .assessment import (
    AssessorProposal,
    Attempt,
    CriterionResult,
    Evaluation,
    EvaluationReview,
    EvaluatorProvenance,
    NextAction,
    Observation,
    ObservationProposal,
    ReadinessItem,
    ReadinessReport,
    ResponseExcerpt,
    SkillProjection,
)
from .base import CONTRACT_SCHEMA_VERSION, StrictModel
from .catalog import (
    GoalTemplate,
    GoalTemplateCatalog,
    GoalTemplateTarget,
    SkillCatalog,
    SkillCatalogEntry,
)
from .claim import CLAIM_SCHEMA_VERSION, CompetencyClaim
from .deletion import DeleteSourceResult, DeletionCount, DeletionReceipt, DeletionRequest
from .enums import (
    V1_ERROR_CODES,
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
from .export import JourneyExport, MasterPrompt, SourceManifestEntry
from .gap_analysis import GapAnalysis
from .goal import Goal, GoalTarget, GoalType, TargetBasis
from .goal_gap import GoalGap, GoalGapItem, GoalGapState
from .journey import Journey, JourneyConstraints
from .knowledge import Concept, Relation, RelationV2, SharedEntity, Skill, Technology
from .live import (
    BudgetState,
    LiveSmokeResult,
    PromptOptimizationReport,
    PromptVariant,
    PromptVariantResult,
    SpendRecord,
)
from .notebook import (
    Citation,
    ClaimCitation,
    ContextBudget,
    CoverageFacet,
    CoverageReport,
    LearningNotebook,
    Lesson,
    LessonSourcePack,
    ManifestPassage,
    NotebookNote,
    NotebookNoteList,
    NotebookNoteVersion,
    NotebookSelectionRevision,
    ResearchBudget,
    ResearchRun,
    RetrievalManifest,
    RetrievalOmission,
    SessionDraft,
    SessionTurnRef,
    SourceEvaluation,
    SourcePackRef,
    StudySession,
    TutorProposal,
    TutorTurn,
)
from .path import (
    PathChangePreview,
    PathChangeRequest,
    PathStep,
    ProgressCheck,
    SkillPathVersion,
    StepKind,
    StepProgress,
    StepState,
)
from .planning import (
    Activity,
    LearningObjective,
    PlanActivityChange,
    PlanAppendixContent,
    PlanDocument,
    PlanGenerationResult,
    PlanInputVersion,
    PlanNarrative,
    PlanProposal,
    PlanRevisionDiff,
    PlanSectionContent,
    PlanVersion,
    PlanWeek,
    PostponedObjective,
    ProposedActivity,
    ProposedObjective,
    ProposedRubric,
    Rubric,
    RubricCriterion,
    ScheduleProblem,
    ScheduleValidation,
    UncoveredObjective,
    WeekLoad,
)
from .profile import CandidateProfileVersion, Experience, ProfileCorrection
from .requirements import JobSnapshot, Requirement
from .research import ProposedResearchQuery, ResearchQueryProposal
from .scope import Scope
from .skill_profile import ProfileSkill, SelfReportedLevel, SkillProfileVersion
from .sources import SourceSnapshot, SourceSpan

#: JSON Schema dialect every exported file declares; matches pydantic's default dialect.
JSON_SCHEMA_DIALECT: Final[str] = "https://json-schema.org/draft/2020-12/schema"

#: Committed schema root; one subdirectory per wire contract version.
SCHEMA_ROOT: Final[Path] = Path(__file__).resolve().parent / "schema"

#: Committed schema directory for wire contract version 1, frozen when I1.10 published v2.
SCHEMA_V1_DIRECTORY: Final[Path] = SCHEMA_ROOT / "v1"

#: Committed schema directory for wire contract version 2, added by the F-03 claim event.
SCHEMA_V2_DIRECTORY: Final[Path] = SCHEMA_ROOT / "v2"

#: Committed schema directory for the third publication set, added by the I2–I4 contract freeze.
SCHEMA_V3_DIRECTORY: Final[Path] = SCHEMA_ROOT / "v3"

#: Committed schema directory for the fourth publication set, added by the I5 goal-layer freeze.
SCHEMA_V4_DIRECTORY: Final[Path] = SCHEMA_ROOT / "v4"

#: Committed schema directory for the fifth publication set, added by the gap record's version 3.
SCHEMA_V5_DIRECTORY: Final[Path] = SCHEMA_ROOT / "v5"

#: Ordinal of the I2–I4 publication set, which is also its `v3` directory label.
#:
#: Not a wire contract version: every model in the set declares the unchanged
#: `CONTRACT_SCHEMA_VERSION` of 1, because plan §7.1 froze new documents rather than a new version
#: of an existing one. The value exists because a schema directory and its manifest entry need a
#: distinct ordinal: `manifest_entries` and the drift report qualify a file by it, and two sets must
#: never share one, or a committed file could be compared against another set's directory.
I2_I4_SET_VERSION: Final[Literal[3]] = 3

#: Ordinal of the I5 publication set, which is also its `v4` directory label.
#:
#: Not a wire contract version, for the same reason `I2_I4_SET_VERSION` is not one: every model in
#: the set still declares the unchanged `CONTRACT_SCHEMA_VERSION` of 1, because the goal layer froze
#: new documents rather than a new version of a published one (D-33). The value exists because a
#: schema directory and its manifest entry need a distinct ordinal: `manifest_entries` and the drift
#: report qualify a file by it, and two sets must never share one, or a committed file could be
#: compared against another set's directory.
I5_SET_VERSION: Final[Literal[4]] = 4

#: Ordinal of the gap record's version-3 publication set, which is also its `v5` directory label.
#:
#: Not a wire contract version, unlike `CLAIM_SCHEMA_VERSION`: the directory keeps the next free
#: ordinal because the earlier ordinals belong to the I2–I4 and I5 publication sets, while the
#: document inside declares `gap_analysis.GAP_ANALYSIS_SCHEMA_VERSION` of 3. The value exists
#: because a schema directory and its manifest entry need a distinct ordinal: `manifest_entries` and
#: the drift report qualify a file by it, and two sets must never share one.
GAP_ANALYSIS_SET_VERSION: Final[Literal[5]] = 5

#: A contract that is exported as one JSON Schema file.
type SchemaTarget = type[StrictModel] | type[StrEnum] | FrozenEnumContract | FrozenSchemaDocument

#: A schema target the exporter can render from its live contract.
type RenderableSchemaTarget = type[StrictModel] | type[StrEnum] | FrozenEnumContract


@dataclass(frozen=True, slots=True)
class FrozenEnumContract:
    """A committed enum grammar rendered from a pinned member list rather than the live enum.

    A version's published enum grammar is an artefact, not a view of today's module: an additive
    member on the live `StrEnum` would otherwise rewrite the older version's document. This target
    carries the value list that version actually published, so its bytes stay stable while the
    live vocabulary grows in a later version's file.

    Attributes:
        name: Contract name; the committed file is `<name>.json` and the document's `title` is
            `name`, exactly as a live `StrEnum` target renders.
        values: Member values in the order the version published them, which is the order the
            document's `enum` list keeps.
    """

    name: str
    values: tuple[str, ...]

    @property
    def __name__(self) -> str:
        """Return the contract name, answering the manifest's name protocol like a class target.

        `SCHEMA_EXPORTS` consumers read `target.__name__` to report the contract set the engine
        speaks. The frozen v1 grammar is one of those contracts, so it answers the same way a
        `StrEnum` or model class does, and no caller has to know which of the three kinds it holds.

        Returns:
            The contract name, which is also the document's `title` and file stem.
        """
        return self.name


#: The frozen v1 `ErrorCode` grammar. `V1_ERROR_CODES` is the fourteen-value list the v1 document
#: published; the live `ErrorCode`, with CP9's two transport codes, is v2's `ErrorCodeV2.json`.
V1_ERROR_CODE_SCHEMA: Final[FrozenEnumContract] = FrozenEnumContract(
    name="ErrorCode",
    values=V1_ERROR_CODES,
)


@dataclass(frozen=True, slots=True)
class FrozenSchemaDocument:
    """A published schema document pinned by digest rather than rendered from its live contract.

    A closed vocabulary grows, and a record gains a version. Either event changes what the live
    model renders, while the document already published must keep the bytes a consumer reads: the
    contract version a published file declares is that file's grammar, so rewriting it would
    retroactively change what an accepted document meant. This target therefore pins the published
    file by SHA-256 and carries no rendering. It stays in its version's export list, so the manifest
    still names it, the meta document still reports it and the drift check still guards it; only the
    writer refuses to regenerate it, which is what freezing means.

    A document is frozen in place of the two alternatives: re-rendering the live contract (which
    would rewrite a published version's file) and deleting the file (which would take away a
    version a stored record still declares).

    Attributes:
        name: Contract name. The committed file is `<name>.json` and a live export of the same
            contract renders under the same name, so an inventory keeps one spelling per contract.
        sha256: Lowercase SHA-256 of the canonical committed bytes, line endings normalised to LF,
            exactly as `schema_digest` measures a rendered contract.
    """

    name: str
    sha256: str

    @property
    def __name__(self) -> str:
        """Return the contract name, answering the manifest's name protocol like a class target.

        `describe_contracts` reports every exported contract by `__name__`, so a frozen document
        must answer the same way a model or enum class does and the contract inventory must not
        shift because a document became frozen.

        Returns:
            The contract name, which is also the document's `title` and file stem.
        """
        return self.name


#: The frozen v1 `GapRecord` document. ADR-017 decision 2 adds a sixth gap classification, and
#: `GapClassification` is embedded in this document's `$defs`, so exporting the live `GapRecord`
#: would rewrite a published v1 file. The digest is the committed v1 document exactly as the frozen
#: v1 set holds it, which is what every writer and gate reproduces from then on.
GAP_RECORD_V1_SCHEMA: Final[FrozenSchemaDocument] = FrozenSchemaDocument(
    name="GapRecord",
    sha256="efac90c9913dc76d8ca52ee40468829feb9db62018246bba5b161e8945bd9a0a",
)

#: The frozen v2 `GapAnalysis` document. The record itself moves to contract version 3, which is a
#: new document in a new set; the version-2 document keeps the five-class grammar it published, so a
#: consumer that reads `schema/v2/GapAnalysis.json` still gets a version-2 grammar.
GAP_ANALYSIS_V2_SCHEMA: Final[FrozenSchemaDocument] = FrozenSchemaDocument(
    name="GapAnalysis",
    sha256="a62e6e65916688e1c92efa9c12157bb6ca1c67cb90e2b863e25b127cdacc1cc0",
)

#: File name a contract publishes under when its class name would collide across versions.
#:
#: Every other contract's file name is its class name. The error vocabulary is the exception the
#: version split creates: v1 keeps `ErrorCode.json` (the frozen grammar above) while the live
#: `ErrorCode` publishes its additive v2 grammar as `ErrorCodeV2.json`, so the version sets share no
#: file name and a consumer still chooses by version rather than by guess.
CONTRACT_FILE_NAME_OVERRIDES: Final[Mapping[SchemaTarget, str]] = MappingProxyType(
    {ErrorCode: "ErrorCodeV2"}
)

#: Every contract exported to `schema/v1/`: the closed enums of `enums.py`, then the scope,
#: envelope, knowledge, source, notebook and journey-scoped models.
#:
#: Adding a model or enum to the contract package means adding it here in the same change; the
#: drift test proves the manifest, the committed files and a fresh export all agree. The
#: knowledge, source, notebook, journey, profile, requirement, planning and evidence vocabularies
#: are defined in their own modules, not in `enums.py`, so they are mirrored to JSON Schema through
#: the models that use them instead of as standalone enum files.
#:
#: `ErrorCode` appears here as `V1_ERROR_CODE_SCHEMA`, the frozen v1 grammar, rather than as the
#: live enum: CP9 added two codes to the live vocabulary and published them in v2, so exporting
#: the class here would have rewritten a published v1 document. `SharedEntity` is exported although
#: it is the shared base of the three entity types: it is the one schema that validates "any
#: canonical shared entity", and it shares the closed field set the concrete types refine.
#: `ScheduleValidation`, `WeekLoad` and `ScheduleProblem` are exported because they are the typed
#: result `validate_schedule` returns to the API, not only an internal helper.
SCHEMA_EXPORTS: Final[tuple[SchemaTarget, ...]] = (
    CoverageState,
    V1_ERROR_CODE_SCHEMA,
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
    GAP_RECORD_V1_SCHEMA,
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
#: `GapAnalysis` published its version-2 document here: IDD §5.2's gap projection with the typed
#: basis and pinned lineage plan §5's candidate-evidence decision requires. It shares the
#: `gap:<uuid7>` record identity with the frozen v1 `GapRecord`. The version-3 document of the same
#: record publishes in `schema/v5/` under the same file name, so this entry is the frozen
#: `GAP_ANALYSIS_V2_SCHEMA` target: a version-2 reader keeps the grammar it was published with, and
#: the store selects the model from the version each stored payload declares.
#:
#: `ErrorCode` is CP9's version event: the live vocabulary gained `PAYLOAD_TOO_LARGE` and
#: `UNSUPPORTED_MEDIA_TYPE`, so the sixteen-value grammar publishes here as `ErrorCodeV2.json` while
#: the frozen fourteen-value v1 file keeps its name, bytes and hash. Exporting the class here rather
#: than a pinned grammar is what would make a published v1 byte move, so the v1 set never does.
SCHEMA_V2_EXPORTS: Final[tuple[SchemaTarget, ...]] = (
    CompetencyClaim,
    RelationV2,
    GAP_ANALYSIS_V2_SCHEMA,
    ErrorCode,
)

#: Every contract exported to `schema/v3/` — the additive I2–I4 contracts plan §7.1 froze.
#:
#: These are new documents, not new versions of a published one, so no v1 or v2 file moves and no
#: model here declares a wire version above 1. The set is grouped by the module that owns each
#: contract: the planning proposal, rubric and plan document (I2), the lesson, session, turn and
#: retrieval manifest (I3), the attempt, evaluation, observation, projection and readiness records
#: (I4), the portable export, the live spend ledger and the deletion receipt. The closed
#: vocabularies they use (`RubricOutcome`, `ProjectionState`, `ReadinessCoverage` and the rest) are
#: mirrored through these models rather than published as standalone files, exactly as the v1 set
#: does for the knowledge and notebook vocabularies.
SCHEMA_I2_I4_EXPORTS: Final[tuple[SchemaTarget, ...]] = (
    # Planning: the proposal a model returns, the rubric it freezes and the document it renders.
    ProposedObjective,
    RubricCriterion,
    Rubric,
    ProposedRubric,
    ProposedActivity,
    PlanNarrative,
    PlanProposal,
    PlanSectionContent,
    PlanAppendixContent,
    PlanDocument,
    PlanGenerationResult,
    # The plan revision a learner proposes and approves (P1): one change, its postponement impact
    # and the diff that binds both to the two versions it compares.
    PlanActivityChange,
    PostponedObjective,
    PlanRevisionDiff,
    # Notebook: what a turn was grounded on and what a lesson and session pin.
    ContextBudget,
    ManifestPassage,
    RetrievalOmission,
    RetrievalManifest,
    Lesson,
    SessionTurnRef,
    SessionDraft,
    StudySession,
    ClaimCitation,
    TutorProposal,
    TutorTurn,
    NotebookSelectionRevision,
    # Assessment: the immutable attempt, its judgement and what the learner is shown.
    ResponseExcerpt,
    CriterionResult,
    EvaluatorProvenance,
    Attempt,
    ObservationProposal,
    Observation,
    EvaluationReview,
    Evaluation,
    AssessorProposal,
    SkillProjection,
    ReadinessItem,
    NextAction,
    ReadinessReport,
    # Export: the portable journey artefact and its metadata-only source manifest.
    SourceManifestEntry,
    MasterPrompt,
    JourneyExport,
    # Live: the integer micro-USD spend ledger and the bounded live evaluation report.
    SpendRecord,
    BudgetState,
    PromptVariant,
    PromptVariantResult,
    PromptOptimizationReport,
    LiveSmokeResult,
    # Deletion: the confirmed request and the hashed receipt.
    DeletionCount,
    DeletionReceipt,
    DeletionRequest,
    # Research planning: the public queries a model proposes for the runtime to approve.
    ProposedResearchQuery,
    ResearchQueryProposal,
)

#: Every contract exported to `schema/v4/` — the additive I5 goal-layer contracts plan §7.1 froze.
#:
#: These are new documents, not new versions of a published one, so no v1, v2 or v3 file moves and
#: no model here declares a wire version above 1 (D-33). The set is grouped by the module that owns
#: each contract: the owner-scoped skill profile and its self-reported level (skill_profile), the
#: versioned goal and its basis-labelled targets (goal), the derived path, its progress fold and its
#: change preview (path), the derived goal gap (goal_gap), and the two reviewed catalogues a goal
#: picker reads (catalog).
#:
#: Every new enum is exported here as well, unlike the v1 and v3 sets, which mirror their closed
#: vocabularies through the models that use them. The reason is the card's own acceptance: the I5
#: vocabularies are the contract the web client switches on — a goal type, a target basis, a
#: self-reported level, a step kind, a step state and a gap state — so each publishes its own closed
#: document and the client can validate one without holding a model.
SCHEMA_I5_EXPORTS: Final[tuple[SchemaTarget, ...]] = (
    # Skill profile: the owner-scoped, versioned self-report and its closed level vocabulary.
    SelfReportedLevel,
    ProfileSkill,
    SkillProfileVersion,
    # Goal: the closed goal and basis vocabularies, the labelled target and the version record.
    GoalType,
    TargetBasis,
    GoalTarget,
    Goal,
    # Path: the derived path, its steps, the progress fold and the change preview (D-28–D-29, D-40).
    StepKind,
    StepState,
    PathStep,
    SkillPathVersion,
    StepProgress,
    ProgressCheck,
    PathChangeRequest,
    PathChangePreview,
    # Goal gap: the derived coverage projection and its closed state vocabulary.
    GoalGapState,
    GoalGapItem,
    GoalGap,
    # Catalogues: the reviewed shared entities and the reviewed goal templates.
    SkillCatalogEntry,
    SkillCatalog,
    GoalTemplateTarget,
    GoalTemplate,
    GoalTemplateCatalog,
    # Source deletion: the content-free receipt of one removed source (B5.04).
    DeleteSourceResult,
    # Notes: the versioned private note and the newest-first listing the notes surface publishes
    # (I5.14). Both are additive v4 documents, so the frozen v1 `NotebookNote` keeps its file.
    NotebookNoteVersion,
    NotebookNoteList,
)

#: Every contract exported to `schema/v5/` — the gap record's version-3 document.
#:
#: ADR-017 decision 2 adds a sixth gap classification, which is a wire version event for the same
#: `gap:<uuid7>` record: `GapAnalysis` declares version 3 and publishes here. The documents that
#: embed the five-member vocabulary cannot be re-rendered — `schema/v1/GapRecord.json` and
#: `schema/v2/GapAnalysis.json` are frozen at their published bytes — so this set is the only place
#: the live grammar publishes, and no v1, v2, v3 or v4 file moves.
SCHEMA_GAP_ANALYSIS_EXPORTS: Final[tuple[SchemaTarget, ...]] = (GapAnalysis,)


@dataclass(frozen=True, slots=True)
class SchemaSet:
    """One committed contract-version directory and the contracts exported into it.

    Attributes:
        version: Ordinal this set publishes under, which is also its directory label. v1 keeps
            `CONTRACT_SCHEMA_VERSION` and v2 is the claim event's version 2, so each of those two
            equals the wire version every contract in the set declares; v3 is a publication ordinal
            for new documents that declare the shared version 1.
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

#: The additive v2 contract set published beside v1: the claim event, the gap projection and
#: CP9's error vocabulary. Every member was added by a recorded version event and none moved a v1
#: file, so the set's wire version stays 2.
SCHEMA_V2_SET: Final[SchemaSet] = SchemaSet(
    version=CLAIM_SCHEMA_VERSION,
    directory=SCHEMA_V2_DIRECTORY,
    exports=SCHEMA_V2_EXPORTS,
)

#: The additive I2–I4 publication set: new documents plan §7.1 froze, published beside v1 and v2.
SCHEMA_I2_I4_SET: Final[SchemaSet] = SchemaSet(
    version=I2_I4_SET_VERSION,
    directory=SCHEMA_V3_DIRECTORY,
    exports=SCHEMA_I2_I4_EXPORTS,
)

#: The additive I5 publication set: the goal-layer documents plan §7.1 froze, published beside
#: v1–v3 without moving one of their bytes.
SCHEMA_I5_SET: Final[SchemaSet] = SchemaSet(
    version=I5_SET_VERSION,
    directory=SCHEMA_V4_DIRECTORY,
    exports=SCHEMA_I5_EXPORTS,
)

#: The gap record's version-3 publication set: one document, published beside a frozen v2 copy.
SCHEMA_GAP_ANALYSIS_SET: Final[SchemaSet] = SchemaSet(
    version=GAP_ANALYSIS_SET_VERSION,
    directory=SCHEMA_V5_DIRECTORY,
    exports=SCHEMA_GAP_ANALYSIS_EXPORTS,
)

#: Every committed set, in the order `export-schemas` writes them.
SCHEMA_SETS: Final[tuple[SchemaSet, ...]] = (
    SCHEMA_V1_SET,
    SCHEMA_V2_SET,
    SCHEMA_I2_I4_SET,
    SCHEMA_I5_SET,
    SCHEMA_GAP_ANALYSIS_SET,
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


@dataclass(frozen=True, slots=True)
class SchemaEntry:
    """One exported contract as the manifest records it: its version, file name and hash.

    Attributes:
        version: Ordinal of the set the contract publishes in, which qualifies its file name.
        name: Committed file name inside the set's directory.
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
        target: Contract in one `SchemaSet`'s exports.

    Returns:
        The contract's file name with a `.json` suffix. A frozen enum grammar uses the name it
        published under; a live contract uses its class name unless
        `CONTRACT_FILE_NAME_OVERRIDES` records the one versioned spelling it publishes as.
    """
    if isinstance(target, FrozenEnumContract):
        return f"{target.name}.json"
    return f"{CONTRACT_FILE_NAME_OVERRIDES.get(target, target.__name__)}.json"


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


def _render_enum(name: str, values: Sequence[str]) -> str:
    """Render one closed enum vocabulary to its canonical committed text.

    Args:
        name: Contract name the document's `title` carries.
        values: Member values in published order, which is the order `enum` keeps.

    Returns:
        Sorted-key JSON ending in one newline, shaped exactly like a live `StrEnum` export so a
        frozen grammar and the class it was taken from render incomparable bytes only when a value
        actually changed.
    """
    document: dict[str, object] = {
        "$schema": JSON_SCHEMA_DIALECT,
        "enum": list(values),
        "title": name,
        "type": "string",
    }
    return _render_json(document)


def render_schema(target: RenderableSchemaTarget) -> str:
    """Render one exported contract to deterministic JSON Schema text.

    Args:
        target: A `StrEnum` vocabulary, a frozen enum grammar, or a `StrictModel` contract. A frozen
            document is excluded from this parameter type: it has no rendering, so the caller that
            wants every published file reads `render_schema_set` and the frozen entries beside it.

    Returns:
        Canonical JSON text for the contract's validation schema.
    """
    if isinstance(target, FrozenEnumContract):
        return _render_enum(target.name, target.values)
    if issubclass(target, StrEnum):
        return _render_enum(
            target.__name__, [member.value for member in target.__members__.values()]
        )
    # The parameter type excludes the frozen document, so the remaining branch is a model.
    model_document: dict[str, object] = dict(target.model_json_schema(mode="validation"))
    model_document["$schema"] = JSON_SCHEMA_DIALECT
    return _render_json(model_document)


def schema_digest(target: SchemaTarget) -> str:
    """Return the SHA-256 of one contract's canonical committed bytes.

    Args:
        target: Contract listed in one `SchemaSet`: a live class, a frozen grammar or a frozen
            document.

    Returns:
        For a renderable contract, the lowercase hex digest of the UTF-8 text `render_schema`
        produces, so the value is independent of the platform that wrote the file and of a
        checkout's line-ending policy. For a frozen document, the digest the manifest pinned when
        that version published it, which is the same measure of the same bytes.
    """
    if isinstance(target, FrozenSchemaDocument):
        return target.sha256
    return hashlib.sha256(render_schema(target).encode("utf-8")).hexdigest()


def render_schema_set(schema_set: SchemaSet) -> dict[str, str]:
    """Render every live contract of one committed version to its file content.

    A frozen document is not rendered and so does not appear here; its committed bytes are compared
    by `schema_drift` against the digest the manifest records.

    Args:
        schema_set: Version and manifest whose contracts are rendered.

    Returns:
        Mapping of file name to canonical JSON text, sorted by file name.
    """
    rendered = {
        export_name(target): render_schema(target)
        for target in schema_set.exports
        if not isinstance(target, FrozenSchemaDocument)
    }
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


def _frozen_documents(schema_set: SchemaSet) -> dict[str, FrozenSchemaDocument]:
    """Index one version's frozen documents by committed file name.

    Args:
        schema_set: Version and manifest whose frozen documents are collected.

    Returns:
        File name to frozen document, for the entries `render_schema_set` deliberately omits.
    """
    return {
        export_name(target): target
        for target in schema_set.exports
        if isinstance(target, FrozenSchemaDocument)
    }


def schema_drift(schema_set: SchemaSet, directory: Path | None = None) -> tuple[str, ...]:
    """Compare one version's schema directory with what the manifest publishes.

    A live contract is compared byte for byte with a fresh rendering. A frozen document has no
    rendering, so its committed bytes are compared with the digest the manifest pinned when that
    version published it: editing a frozen file is drift exactly as editing a rendered one is.

    Args:
        schema_set: Version and manifest whose contracts are compared.
        directory: Directory to compare against; defaults to the version's committed directory, so
            a caller can check one export in a temporary copy.

    Returns:
        Sorted problem descriptions prefixed with the version (`v1/`, `v2/`) and `missing`, `stale`
        or `unexpected`; empty when the directory is what the manifest publishes.
    """
    target_directory = schema_set.directory if directory is None else directory
    rendered = render_schema_set(schema_set)
    frozen = _frozen_documents(schema_set)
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
    for frozen_name, frozen_document in sorted(frozen.items()):
        path = target_directory / frozen_name
        if not path.is_file():
            problems.append(f"missing {prefix}{frozen_name}")
            continue
        committed_digest = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        if committed_digest != frozen_document.sha256:
            problems.append(f"stale {prefix}{frozen_name}")
    published = set(rendered) | set(frozen)
    for path in sorted(target_directory.glob("*.json")):
        if path.name not in published:
            problems.append(f"unexpected {prefix}{path.name}")
    return tuple(sorted(problems))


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

    A frozen document is never written and never removed: its published bytes are the artefact, so
    this function neither regenerates it nor deletes it, and only `schema_drift` may report it.

    Args:
        schema_set: Version and manifest whose contracts are written.
        directory: Directory to write; defaults to the version's committed directory and is created
            when absent.

    Returns:
        Summary of written, unchanged and removed file names for that version. A frozen document
        appears in neither tuple, because the writer does not touch it either way.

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
    published = set(rendered) | set(_frozen_documents(schema_set))
    removed: list[str] = []
    for stale_path in sorted(target_directory.glob("*.json")):
        if stale_path.name in published:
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
