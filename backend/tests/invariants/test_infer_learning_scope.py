"""INF-E02: generation-scope and citation parity for the frozen learning cases.

INF-E01 froze the five learning-generation cases, among them one lesson and one curriculum draft;
INF-D01 froze the inference allowlist and its refusal rules. Nothing yet stated, for the
*generation* path, which objective, skill, prerequisite
and citation references a generated lesson or curriculum may name — so a regression that widened
the generator's allowlist would not fail a label. `evaluations/inference/learning-scope-labels.json`
publishes that parity as data, and this module is its gate.

**A fixture pin, not a measurement.** Every expectation here is a closed synthetic label: it states
which key a generation stage must permit and which it must refuse, with a closed reason word. No
test calls a model, provider, clock, database or network, mints an identifier or measures anything.
A live generation run is INF-E03 to INF-E06 work; this module only proves that the frozen vocabulary
and the frozen learning corpus still agree with the allowlist a generation stage reads.

**The labels resolve in the frozen cases.** The lesson case, its objective and its pack version, the
two acceptable passages of its one claim and its third pinned source all come from
`learning-manifest.json` and `learning-expectations.json` through `load_learning_cases`, so a label
that drifts from the corpus fails here rather than in a later experiment. The requirement identifier
and its reviewed skill mapping are the inferred requirement of the frozen backend-01 annotation, and
the prerequisite is the reviewed edge of the committed knowledge graph; the labels copy identifiers,
versions and offsets only, never passage text.

**The existing scope vocabulary is the contract.** Local helpers build the `Requirement` and the
reviewed `KnowledgeGraph` the labels describe and hand them to `build_inference_scope`; this module
adds no scope rule, validator or production change. A skill is admitted only as an exact reviewed
mapping of one requirement version, a prerequisite only from an accepted reviewed graph, and a
citation only at its exact source, snapshot, version and span — with an excluded source refused even
at an exactly matching key.

**Unsupported coverage keeps its existing outcome.** The limited pack case still replays the frozen
`limited` stage outcome, so an unsupported claim continues through the limited/failure path rather
than a new one. The lesson-level validator itself is covered by `test_i3_lesson.py` and is not
re-driven here.
"""

from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, cast

import pytest

from roleward.dev.fixtures import DEFAULT_EVALUATIONS_ROOT
from roleward.engine.contracts.enums import ErrorCode, RelationType
from roleward.engine.contracts.knowledge import (
    ContractValidationError,
    KnowledgeStatus,
    RelationBasis,
)
from roleward.engine.contracts.requirements import (
    Requirement,
    RequirementBasis,
    RequirementPriority,
)
from roleward.engine.runtime.inference_scope import (
    CitationScope,
    InferenceScope,
    build_inference_scope,
)
from roleward.engine.runtime.knowledge_graph import EdgeProvenance, GraphEdge, KnowledgeGraph

if TYPE_CHECKING:
    # Pyright resolves a first-party module from the repository root, while pytest puts `backend/`
    # on its import path and loads the same file as `tests.invariants...`. The runtime branch below
    # is the one pytest uses; this branch only gives the checker the fixture module's types.
    from backend.tests.invariants.inference_learning_fixtures import (
        LearningCase,
        LearningStage,
        StageOutcomeKind,
        load_learning_cases,
        run_scripted_stage,
    )
else:
    from tests.invariants.inference_learning_fixtures import (
        LearningCase,
        LearningStage,
        StageOutcomeKind,
        load_learning_cases,
        run_scripted_stage,
    )

#: The inference fixture directory and the generation-scope label document this card adds.
INFERENCE_ROOT: Final[Path] = DEFAULT_EVALUATIONS_ROOT / "inference"
LABELS_PATH: Final[Path] = INFERENCE_ROOT / "learning-scope-labels.json"

#: The closed document envelope the labels declare.
DOCUMENT_NAME: Final[str] = "roleward.inference-learning-scope"
SCHEMA_VERSION: Final[int] = 1
FIXTURE_TIMESTAMP: Final[str] = "2026-12-07T00:00:00Z"

#: The frozen learning cases the labels resolve against.
LESSON_CASE_ID: Final[str] = "learning-lesson-001"
LIMITED_CASE_ID: Final[str] = "learning-pack-limited-001"
CURRICULUM_CASE_ID: Final[str] = "learning-curriculum-001"

#: Snapshot of the frozen backend-01 job text the inferred requirement belongs to.
JOB_SNAPSHOT_ID: Final[str] = "source:01a24276-7600-71e9-a083-f934c1b2d4e5"

#: Test-local requirement wording; the label document itself carries no requirement text.
REQUIREMENT_TEXT: Final[str] = "Retried writes are handled once, inferred for the generation scope."

#: Test-local rationale for the reviewed prerequisite edge; no source states the relation.
EDGE_RATIONALE: Final[str] = (
    "Synthetic reviewed prerequisite, stated for the generation scope only."
)

#: Document-level keys: the fixed header plus the one scope block and its sample list.
HEADER_KEYS: Final[frozenset[str]] = frozenset(
    {"document", "schema_version", "synthetic", "created_at", "notes"}
)
DOCUMENT_KEYS: Final[frozenset[str]] = HEADER_KEYS | {"scope", "samples"}

#: Keys of the scope block, its requirement pin and one citation candidate.
SCOPE_KEYS: Final[frozenset[str]] = frozenset(
    {
        "case_id",
        "case_version",
        "requirement",
        "objective_id",
        "citation_candidates",
        "excluded_source_id",
    }
)
REQUIREMENT_PART_KEYS: Final[frozenset[str]] = frozenset(
    {"requirement_id", "version", "mapped_skill_ids", "prerequisite_skill_id"}
)
CITATION_KEYS: Final[frozenset[str]] = frozenset(
    {"source_id", "snapshot_id", "version", "span_start", "span_end", "facet"}
)

#: Keys every sample carries, plus the identifiers its kind requires.
SAMPLE_BASE_KEYS: Final[frozenset[str]] = frozenset({"sample_id", "kind", "expect", "reason"})

#: The closed sample set the card requires, in the order the label document states it.
REQUIRED_SAMPLE_IDS: Final[tuple[str, ...]] = (
    "pinned-requirement",
    "wrong-requirement-version",
    "reviewed-mapped-skill",
    "unrelated-skill",
    "reviewed-prerequisite",
    "unreviewed-prerequisite",
    "valid-alternative-primary",
    "valid-alternative-secondary",
    "wrong-source-version",
    "shifted-span",
    "excluded-passage",
)

#: Field names that would mean source text, a locator or a private record leaked into a label.
FORBIDDEN_KEYS: Final[frozenset[str]] = frozenset(
    {
        "answer",
        "body",
        "claim",
        "cv",
        "email",
        "excerpt",
        "learner",
        "locator",
        "messages",
        "name",
        "owner",
        "profile",
        "prompt",
        "source_text",
        "text",
        "title",
        "url",
    }
)

#: One canonical `kind:value` identifier, as the contract grammar spells it.
IDENTIFIER_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_-]*:[A-Za-z0-9._:-]+$")

#: One closed label token: an exact identifier, a case or sample slug, or a reason word.
LABEL_TOKEN_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^(?:[a-z][a-z0-9_-]*:[A-Za-z0-9._:-]+|[a-z][a-z0-9_-]{2,63})$"
)

#: Text shapes no label document may carry, whatever field they appear in.
PRIVATE_TEXT_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"(?:\b(?:https?|ftp|file)://|\bwww\.|[\w.+-]+@[\w-]+\.[\w.-]+)"
)


class ScopeLabelError(Exception):
    """Raised when the generation-scope label document drifts from its closed shape."""


class SampleKind(StrEnum):
    """The reference kind one closed sample names.

    Attributes:
        REQUIREMENT: One requirement key at one record version.
        SKILL: One skill a requirement may or may not map.
        PREREQUISITE: One skill the reviewed graph may or may not state as a prerequisite.
        CITATION: One citation key: source, snapshot, version, span and facet.
    """

    REQUIREMENT = "requirement"
    SKILL = "skill"
    PREREQUISITE = "prerequisite"
    CITATION = "citation"


class SampleExpectation(StrEnum):
    """The answer one sample pins.

    Attributes:
        PERMIT: The scope admits the named key.
        REFUSE: The scope refuses the named key.
    """

    PERMIT = "permit"
    REFUSE = "refuse"


class ScopeReason(StrEnum):
    """The closed reason word one sample carries.

    Attributes:
        EXACT_PIN: The requirement identifier and version are the pinned key.
        VERSION_MISMATCH: Another record version of an otherwise known key.
        REVIEWED_MAPPING: A reviewed `mapped_skill_ids` entry of the pinned requirement.
        UNMAPPED_SKILL: A skill no reviewed mapping of the pinned requirement names.
        REVIEWED_EDGE: A prerequisite the accepted reviewed graph states.
        NO_REVIEWED_EDGE: A skill the reviewed graph never states as a prerequisite.
        EXACT_CANDIDATE: The exact source, snapshot, version and span of a supplied candidate.
        NOT_A_CANDIDATE: A shifted span of an otherwise supplied candidate.
        EXCLUDED_SOURCE: A passage of a source the learner deselected.
    """

    EXACT_PIN = "exact_pin"
    VERSION_MISMATCH = "version_mismatch"
    REVIEWED_MAPPING = "reviewed_mapping"
    UNMAPPED_SKILL = "unmapped_skill"
    REVIEWED_EDGE = "reviewed_edge"
    NO_REVIEWED_EDGE = "no_reviewed_edge"
    EXACT_CANDIDATE = "exact_candidate"
    NOT_A_CANDIDATE = "not_a_candidate"
    EXCLUDED_SOURCE = "excluded_source"


#: Exact keys of one sample per kind: the base keys plus the identifiers that kind names.
SAMPLE_KEYS: Final[Mapping[SampleKind, frozenset[str]]] = MappingProxyType(
    {
        SampleKind.REQUIREMENT: SAMPLE_BASE_KEYS | {"requirement_id", "version"},
        SampleKind.SKILL: SAMPLE_BASE_KEYS | {"requirement_id", "version", "skill_id"},
        SampleKind.PREREQUISITE: SAMPLE_BASE_KEYS | {"skill_id"},
        SampleKind.CITATION: SAMPLE_BASE_KEYS | CITATION_KEYS,
    }
)


@dataclass(frozen=True, slots=True)
class RequirementKey:
    """One requirement identifier at one exact record version.

    Attributes:
        requirement_id: `requirement:<uuid7>` identifier the sample names.
        version: Positive record version the sample pins.
    """

    requirement_id: str
    version: int


@dataclass(frozen=True, slots=True)
class CitationKey:
    """One citation candidate key, with no content of any kind.

    Attributes:
        source_id: Source record the candidate belongs to.
        snapshot_id: Exact snapshot whose text the span addresses.
        version: Positive source version the candidate pins.
        span_start: Zero-based first offset of the passage.
        span_end: Exclusive end offset of the passage.
        facet: Facet label the passage was selected for, or `None`.
    """

    source_id: str
    snapshot_id: str
    version: int
    span_start: int
    span_end: int
    facet: str | None


@dataclass(frozen=True, slots=True)
class RequirementPart:
    """The requirement pin of the scope block before it is flattened into the scope label.

    Attributes:
        key: Requirement identifier and record version.
        mapped_skill_ids: Reviewed mappings the requirement version carries.
        prerequisite_skill_id: Reviewed prerequisite of those mappings.
    """

    key: RequirementKey
    mapped_skill_ids: tuple[str, ...]
    prerequisite_skill_id: str


@dataclass(frozen=True, slots=True)
class GenerationScopeLabel:
    """The one scope block: a frozen lesson case and the keys a generation may name for it.

    Attributes:
        case_id: Learning case the labels resolve against.
        case_version: Exact case version the labels pin.
        requirement: Pinned requirement and its record version.
        mapped_skill_ids: Reviewed skill mappings of that requirement version.
        prerequisite_skill_id: Reviewed prerequisite of the mapped skills.
        objective_id: Approved objective the generated lesson or draft targets.
        citation_candidates: Authorised citation keys, in stored order.
        excluded_source_id: Source the learner deselected; never selectable.
    """

    case_id: str
    case_version: int
    requirement: RequirementKey
    mapped_skill_ids: tuple[str, ...]
    prerequisite_skill_id: str
    objective_id: str
    citation_candidates: tuple[CitationKey, ...]
    excluded_source_id: str


@dataclass(frozen=True, slots=True)
class SampleLabel:
    """One closed expectation: a key, the answer, and the reason the answer holds.

    Only the payload group its kind uses is set, which is what `SAMPLE_KEYS` enforces.

    Attributes:
        sample_id: Stable sample identifier, for example `shifted-span`.
        kind: Reference kind the sample names.
        expect: Whether the scope must permit or refuse the key.
        reason: Closed reason word the answer carries.
        requirement: Requirement key a requirement or skill sample names.
        skill_id: Skill a skill or prerequisite sample names.
        citation: Citation key a citation sample names.
    """

    sample_id: str
    kind: SampleKind
    expect: SampleExpectation
    reason: ScopeReason
    requirement: RequirementKey | None = None
    skill_id: str | None = None
    citation: CitationKey | None = None

    def requirement_key(self) -> RequirementKey:
        """Return the requirement key this sample names.

        Returns:
            The pinned requirement identifier and version.

        Raises:
            ScopeLabelError: If this sample kind carries no requirement key.
        """
        if self.requirement is None:
            raise ScopeLabelError(f"sample {self.sample_id} names no requirement key")
        return self.requirement

    def named_skill(self) -> str:
        """Return the skill identifier this sample names.

        Returns:
            The canonical `skill:<slug>` identifier.

        Raises:
            ScopeLabelError: If this sample kind carries no skill identifier.
        """
        if self.skill_id is None:
            raise ScopeLabelError(f"sample {self.sample_id} names no skill identifier")
        return self.skill_id

    def citation_key(self) -> CitationKey:
        """Return the citation key this sample names.

        Returns:
            The pinned source, snapshot, version, span and facet.

        Raises:
            ScopeLabelError: If this sample kind carries no citation key.
        """
        if self.citation is None:
            raise ScopeLabelError(f"sample {self.sample_id} names no citation key")
        return self.citation


@dataclass(frozen=True, slots=True)
class ScopeLabels:
    """The whole label document in its closed, typed form.

    Attributes:
        scope: The one generation scope block.
        samples: Every closed expectation, in stored order.
    """

    scope: GenerationScopeLabel
    samples: tuple[SampleLabel, ...]


@lru_cache(maxsize=1)
def _read_document() -> dict[str, object]:
    """Read and parse the label document once.

    Returns:
        The parsed JSON object with string keys.

    Raises:
        ScopeLabelError: If the file is missing, is not UTF-8 JSON, or is not a JSON object.
    """
    if not LABELS_PATH.is_file():
        raise ScopeLabelError(f"the generation scope labels are missing at {LABELS_PATH.name}")
    try:
        parsed = json.loads(LABELS_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ScopeLabelError(f"{LABELS_PATH.name} is not valid JSON: {exc}") from exc
    return _object(parsed, LABELS_PATH.name)


@lru_cache(maxsize=1)
def _labels() -> ScopeLabels:
    """Load the labels and prove their header, scope and closed sample set.

    Returns:
        The typed label document.

    Raises:
        ScopeLabelError: If the header is not the fixed synthetic envelope, if the scope block is
            malformed, or if the samples are not exactly the required closed set.
    """
    document = _read_document()
    _require_keys(document, DOCUMENT_KEYS, "labels")
    if _text(document["document"], "labels.document") != DOCUMENT_NAME:
        raise ScopeLabelError(f"labels.document must be {DOCUMENT_NAME}")
    if _version(document["schema_version"], "labels.schema_version") != SCHEMA_VERSION:
        raise ScopeLabelError(f"labels.schema_version must be {SCHEMA_VERSION}")
    if document["synthetic"] is not True:
        raise ScopeLabelError("labels.synthetic must be true; these are synthetic fixture pins")
    if _text(document["created_at"], "labels.created_at") != FIXTURE_TIMESTAMP:
        raise ScopeLabelError(f"labels.created_at must be the fixed {FIXTURE_TIMESTAMP}")
    _text(document["notes"], "labels.notes")
    return ScopeLabels(scope=_scope_label(document["scope"]), samples=_samples(document["samples"]))


def _scope_label(value: object) -> GenerationScopeLabel:
    """Read the one scope block and prove its keys and exclusion.

    Args:
        value: Raw `scope` value from the label document.

    Returns:
        The typed scope block.

    Raises:
        ScopeLabelError: If a key is missing or unknown, an identifier is malformed, a candidate is
            repeated, or a candidate names the excluded source.
    """
    document = _object(value, "labels.scope")
    _require_keys(document, SCOPE_KEYS, "labels.scope")
    requirement = _requirement_part(document["requirement"], "labels.scope.requirement")
    candidates = tuple(
        _citation_key(
            _object(entry, f"labels.scope.citation_candidates[{position}]"),
            f"labels.scope.citation_candidates[{position}]",
        )
        for position, entry in enumerate(
            _array(document["citation_candidates"], "labels.scope.citation_candidates")
        )
    )
    if not candidates:
        raise ScopeLabelError("labels.scope.citation_candidates must hold at least one candidate")
    if len(set(candidates)) != len(candidates):
        raise ScopeLabelError("labels.scope.citation_candidates repeats one exact citation key")
    excluded = _identifier(document["excluded_source_id"], "labels.scope.excluded_source_id")
    if any(candidate.source_id == excluded for candidate in candidates):
        raise ScopeLabelError("a citation candidate belongs to the excluded source")
    return GenerationScopeLabel(
        case_id=_token(document["case_id"], "labels.scope.case_id"),
        case_version=_version(document["case_version"], "labels.scope.case_version"),
        requirement=requirement.key,
        mapped_skill_ids=requirement.mapped_skill_ids,
        prerequisite_skill_id=requirement.prerequisite_skill_id,
        objective_id=_identifier(document["objective_id"], "labels.scope.objective_id"),
        citation_candidates=candidates,
        excluded_source_id=excluded,
    )


def _requirement_part(value: object, where: str) -> RequirementPart:
    """Read the requirement pin of the scope block.

    Args:
        value: Raw `requirement` value from the scope block.
        where: Location string used in error messages.

    Returns:
        The requirement key, its reviewed mappings and its reviewed prerequisite.

    Raises:
        ScopeLabelError: If a key is missing or unknown, a mapping is malformed or repeated, or the
            labelled prerequisite is also named as a mapped skill.
    """
    document = _object(value, where)
    _require_keys(document, REQUIREMENT_PART_KEYS, where)
    skills = _identifiers(document["mapped_skill_ids"], f"{where}.mapped_skill_ids")
    if not skills:
        raise ScopeLabelError(f"{where}.mapped_skill_ids must hold at least one reviewed mapping")
    if len(set(skills)) != len(skills):
        raise ScopeLabelError(f"{where}.mapped_skill_ids repeats one reviewed mapping")
    prerequisite = _identifier(document["prerequisite_skill_id"], f"{where}.prerequisite_skill_id")
    if prerequisite in skills:
        raise ScopeLabelError(f"{where} names one skill as both mapped and prerequisite")
    return RequirementPart(
        key=RequirementKey(
            requirement_id=_identifier(document["requirement_id"], f"{where}.requirement_id"),
            version=_version(document["version"], f"{where}.version"),
        ),
        mapped_skill_ids=skills,
        prerequisite_skill_id=prerequisite,
    )


def _samples(value: object) -> tuple[SampleLabel, ...]:
    """Read the closed sample list, in the order it must declare.

    Args:
        value: Raw `samples` value from the label document.

    Returns:
        Every sample, in stored order.

    Raises:
        ScopeLabelError: If a sample repeats, is malformed, or the list is not exactly the closed
            sample set the card requires.
    """
    entries = _array(value, "labels.samples")
    samples = tuple(
        _sample(entry, f"labels.samples[{position}]") for position, entry in enumerate(entries)
    )
    sample_ids = tuple(sample.sample_id for sample in samples)
    if len(set(sample_ids)) != len(sample_ids):
        raise ScopeLabelError("labels.samples repeats one sample identifier")
    if sample_ids != REQUIRED_SAMPLE_IDS:
        raise ScopeLabelError(
            "labels.samples must pin exactly the closed sample set: "
            + ", ".join(REQUIRED_SAMPLE_IDS)
        )
    return samples


def _sample(value: object, where: str) -> SampleLabel:
    """Read one closed sample and the identifiers its kind names.

    Args:
        value: Raw sample entry.
        where: Location string used in error messages.

    Returns:
        The typed sample.

    Raises:
        ScopeLabelError: If the kind, the expectation or the reason is outside its vocabulary, if a
            key is missing or unknown, or if the payload its kind names is absent.
    """
    document = _object(value, where)
    kind = _member(SampleKind, document["kind"], f"{where}.kind")
    _require_keys(document, SAMPLE_KEYS[kind], where)
    requirement: RequirementKey | None = None
    skill_id: str | None = None
    citation: CitationKey | None = None
    if kind is SampleKind.REQUIREMENT:
        requirement = _requirement_key(document, where)
    elif kind is SampleKind.SKILL:
        requirement = _requirement_key(document, where)
        skill_id = _identifier(document["skill_id"], f"{where}.skill_id")
    elif kind is SampleKind.PREREQUISITE:
        skill_id = _identifier(document["skill_id"], f"{where}.skill_id")
    else:
        citation = _citation_key(document, where)
    return SampleLabel(
        sample_id=_token(document["sample_id"], f"{where}.sample_id"),
        kind=kind,
        expect=_member(SampleExpectation, document["expect"], f"{where}.expect"),
        reason=_member(ScopeReason, document["reason"], f"{where}.reason"),
        requirement=requirement,
        skill_id=skill_id,
        citation=citation,
    )


def _requirement_key(document: Mapping[str, object], where: str) -> RequirementKey:
    """Read the requirement identifier and version one sample names.

    Args:
        document: The sample object, whose keys are already checked for its kind.
        where: Location string used in error messages.

    Returns:
        The pinned requirement key.
    """
    return RequirementKey(
        requirement_id=_identifier(document["requirement_id"], f"{where}.requirement_id"),
        version=_version(document["version"], f"{where}.version"),
    )


def _citation_key(document: Mapping[str, object], where: str) -> CitationKey:
    """Read one citation key from a scope candidate or a citation sample.

    Args:
        document: Object carrying the six citation keys.
        where: Location string used in error messages.

    Returns:
        The pinned citation key.

    Raises:
        ScopeLabelError: If an offset is not a non-negative integer or the span is empty.
    """
    span_start = _offset(document["span_start"], f"{where}.span_start")
    span_end = _offset(document["span_end"], f"{where}.span_end")
    if span_start >= span_end:
        raise ScopeLabelError(f"{where} states span {span_start}:{span_end}, which is empty")
    return CitationKey(
        source_id=_identifier(document["source_id"], f"{where}.source_id"),
        snapshot_id=_identifier(document["snapshot_id"], f"{where}.snapshot_id"),
        version=_version(document["version"], f"{where}.version"),
        span_start=span_start,
        span_end=span_end,
        facet=_facet(document["facet"], f"{where}.facet"),
    )


@lru_cache(maxsize=1)
def _cases() -> Mapping[tuple[str, int], LearningCase]:
    """Load the frozen learning cases once, keyed by case identifier and version.

    Returns:
        Every frozen case, each carrying its pinned expectation.
    """
    return MappingProxyType(
        {
            (case.case_id, case.version): case
            for case in load_learning_cases(DEFAULT_EVALUATIONS_ROOT)
        }
    )


def _case(case_id: str) -> LearningCase:
    """Return the one frozen case with this identifier.

    Args:
        case_id: Case identifier to select.

    Returns:
        The matching case.

    Raises:
        ScopeLabelError: If the frozen registry does not hold exactly one case with this identifier.
    """
    matches = [case for case in _cases().values() if case.case_id == case_id]
    if len(matches) != 1:
        raise ScopeLabelError(f"the frozen registry holds {len(matches)} cases named {case_id}")
    return matches[0]


def _named(labels: ScopeLabels, sample_id: str) -> SampleLabel:
    """Return the one sample with this identifier.

    Args:
        labels: Loaded label document.
        sample_id: Sample identifier to select.

    Returns:
        The matching sample.

    Raises:
        ScopeLabelError: If the label document holds no sample with this identifier.
    """
    for sample in labels.samples:
        if sample.sample_id == sample_id:
            return sample
    raise ScopeLabelError(f"the labels hold no sample named {sample_id}")


def _requirement(label: GenerationScopeLabel) -> Requirement:
    """Build the inferred, reviewed requirement the scope block describes.

    Args:
        label: Generation scope block naming the requirement and its reviewed mappings.

    Returns:
        A validated inferred requirement, accepted as reviewed and pinned at the labelled version.
    """
    return Requirement(
        id=label.requirement.requirement_id,
        snapshot_id=JOB_SNAPSHOT_ID,
        text=REQUIREMENT_TEXT,
        priority=RequirementPriority.UNCERTAIN,
        basis=RequirementBasis.INFERRED,
        span=None,
        target_depth=None,
        mapped_skill_ids=label.mapped_skill_ids,
        review_status=KnowledgeStatus.ACCEPTED,
    )


def _reviewed_graph(
    label: GenerationScopeLabel, *, status: KnowledgeStatus = KnowledgeStatus.ACCEPTED
) -> KnowledgeGraph:
    """Build the reviewed prerequisite graph the labels describe.

    The label states one reviewed mapping and one prerequisite of it, so the graph holds exactly
    that directed `HAS_PREREQUISITE` edge. More than one mapping would leave the edge's dependent
    ambiguous, which is refused rather than guessed.

    Args:
        label: Generation scope block naming the mapped skill and its prerequisite.
        status: Review lifecycle to publish the graph under; accepted unless a test asks otherwise.

    Returns:
        A one-edge graph in the loader's canonical order.

    Raises:
        ScopeLabelError: If the label does not pin exactly one reviewed mapping.
    """
    if len(label.mapped_skill_ids) != 1:
        raise ScopeLabelError(
            "one labelled prerequisite names one dependent; the scope must pin one reviewed mapping"
        )
    edge = GraphEdge(
        from_id=label.mapped_skill_ids[0],
        to_id=label.prerequisite_skill_id,
        type=RelationType.HAS_PREREQUISITE,
        basis=RelationBasis.INFERRED,
        status=KnowledgeStatus.ACCEPTED,
        condition=None,
        rationale=EDGE_RATIONALE,
        provenance=EdgeProvenance(
            publisher="synthetic fixture",
            reference="in-memory generation scope probe, never committed",
            version="1",
            licence="internal",
            permission_basis="pedagogical_inference",
        ),
    )
    return KnowledgeGraph(version=1, seed_version=1, review_status=status, edges=(edge,))


def _cite(key: CitationKey) -> CitationScope:
    """Build one citation candidate from its label.

    Args:
        key: The pinned source, snapshot, version, span and facet.

    Returns:
        The validated candidate key.
    """
    return CitationScope(
        source_id=key.source_id,
        snapshot_id=key.snapshot_id,
        version=key.version,
        span_start=key.span_start,
        span_end=key.span_end,
        facet=key.facet,
    )


def _scope(
    label: GenerationScopeLabel, *, candidates: Sequence[CitationScope] | None = None
) -> InferenceScope:
    """Build the labelled generation scope over the reviewed graph.

    Args:
        label: Generation scope block to publish.
        candidates: Citation candidates to supply; `None` uses the labels' own candidates.

    Returns:
        The frozen allowlist a generation stage reads.
    """
    supplied = (
        tuple(_cite(candidate) for candidate in label.citation_candidates)
        if candidates is None
        else tuple(candidates)
    )
    return build_inference_scope(
        requirements=(_requirement(label),),
        citation_candidates=supplied,
        objective_ids=(label.objective_id,),
        excluded_source_ids=(label.excluded_source_id,),
        graph=_reviewed_graph(label),
    )


def _permits(scope: InferenceScope, sample: SampleLabel) -> bool:
    """Evaluate one closed sample against a built scope.

    Args:
        scope: The allowlist to ask.
        sample: The sample naming one requirement, skill, prerequisite or citation key.

    Returns:
        The `permits_*` answer for that key.

    Raises:
        ScopeLabelError: If the sample kind carries no key of the kind it names.
    """
    if sample.kind is SampleKind.REQUIREMENT:
        key = sample.requirement_key()
        return scope.permits_requirement(key.requirement_id, key.version)
    if sample.kind is SampleKind.SKILL:
        key = sample.requirement_key()
        return scope.permits_skill(key.requirement_id, key.version, sample.named_skill())
    if sample.kind is SampleKind.PREREQUISITE:
        return scope.permits_prerequisite(sample.named_skill())
    if sample.kind is SampleKind.CITATION:
        return scope.permits_citation(_cite(sample.citation_key()))
    raise ScopeLabelError(f"sample {sample.sample_id} names an unknown reference kind")


def _canonical_key(candidate: CitationScope) -> tuple[str, str, int, int, int, bool, str]:
    """Return the documented total order key of one citation candidate.

    Args:
        candidate: Candidate to key.

    Returns:
        Source, snapshot, version, start, end, whether a facet is present, and the facet text.
    """
    facet = candidate.facet
    return (
        candidate.source_id,
        candidate.snapshot_id,
        candidate.version,
        candidate.span_start,
        candidate.span_end,
        facet is not None,
        facet if facet is not None else "",
    )


def _pinned_alternatives(case: LearningCase) -> tuple[tuple[str, int, int], ...]:
    """Return the snapshot and offsets of every passage the lesson case pins.

    Args:
        case: The frozen lesson case.

    Returns:
        One `(snapshot_id, start, end)` triple per acceptable passage, in stored order.

    Raises:
        ScopeLabelError: If the case carries no expectation, pins no passage, or pins a malformed
            passage alternative.
    """
    expectation = case.expectation
    if expectation is None:
        raise ScopeLabelError(f"case {case.case_id} carries no pinned expectation")
    claims = cast("Sequence[Mapping[str, object]]", expectation.facts["citation_alternatives"])
    triples: list[tuple[str, int, int]] = []
    for claim in claims:
        spans = cast("Sequence[Mapping[str, object]]", claim["alternatives"])
        for span in spans:
            snapshot = span["snapshot_id"]
            start = span["start"]
            end = span["end"]
            if not isinstance(snapshot, str) or not isinstance(start, int):
                raise ScopeLabelError(f"case {case.case_id} pins a malformed passage alternative")
            if not isinstance(end, int):
                raise ScopeLabelError(f"case {case.case_id} pins a malformed passage alternative")
            triples.append((snapshot, start, end))
    if not triples:
        raise ScopeLabelError(f"case {case.case_id} pins no passage alternative")
    return tuple(triples)


def _walk_keys(value: object) -> Iterator[str]:
    """Yield every object key below one parsed label payload, depth first.

    Args:
        value: Parsed JSON value to walk.

    Yields:
        Each string key, once per occurrence.
    """
    if isinstance(value, Mapping):
        for key, item in cast("Mapping[object, object]", value).items():
            if isinstance(key, str):
                yield key
            yield from _walk_keys(item)
    elif isinstance(value, list | tuple):
        for item in cast("Sequence[object]", value):
            yield from _walk_keys(item)


def _walk_strings(value: object, where: str) -> Iterator[tuple[str, str]]:
    """Yield every string below one parsed label payload with its location.

    Args:
        value: Parsed JSON value to walk.
        where: Location prefix used in messages.

    Yields:
        The location and the string found there.
    """
    if isinstance(value, str):
        yield where, value
    elif isinstance(value, Mapping):
        for key, item in cast("Mapping[object, object]", value).items():
            yield from _walk_strings(item, f"{where}.{key}")
    elif isinstance(value, list | tuple):
        for position, item in enumerate(cast("Sequence[object]", value)):
            yield from _walk_strings(item, f"{where}[{position}]")


def _member[E: StrEnum](vocabulary: type[E], value: object, where: str) -> E:
    """Read one label word as a member of its closed vocabulary.

    Args:
        vocabulary: The `StrEnum` class the word must belong to.
        value: Raw label value.
        where: Location string used in error messages.

    Returns:
        The matching member.

    Raises:
        ScopeLabelError: If the value is not a member of the vocabulary.
    """
    text = _text(value, where)
    try:
        return vocabulary(text)
    except ValueError as exc:
        raise ScopeLabelError(f"{where} is not a member of {vocabulary.__name__}") from exc


def _object(value: object, where: str) -> dict[str, object]:
    """Require one label value to be a JSON object with string keys.

    Args:
        value: Raw value.
        where: Location string used in error messages.

    Returns:
        The value as a string-keyed dictionary.

    Raises:
        ScopeLabelError: If the value is not an object or carries a non-string key.
    """
    if not isinstance(value, dict):
        raise ScopeLabelError(f"{where} must be a JSON object")
    entries = cast("Mapping[object, object]", value)
    document: dict[str, object] = {}
    for key, item in entries.items():
        if not isinstance(key, str):
            raise ScopeLabelError(f"{where} must use string keys")
        document[key] = item
    return document


def _array(value: object, where: str) -> list[object]:
    """Require one label value to be a JSON array.

    Args:
        value: Raw value.
        where: Location string used in error messages.

    Returns:
        The value as a list.

    Raises:
        ScopeLabelError: If the value is not an array.
    """
    if not isinstance(value, list):
        raise ScopeLabelError(f"{where} must be a JSON array")
    return list(cast("Sequence[object]", value))


def _require_keys(document: Mapping[str, object], expected: frozenset[str], where: str) -> None:
    """Require one object to carry exactly the documented keys.

    Args:
        document: Object to check.
        expected: Exact key set the object must carry.
        where: Location string used in error messages.

    Raises:
        ScopeLabelError: If a key is missing or an unknown key is present.
    """
    actual = frozenset(document)
    if actual == expected:
        return
    missing = sorted(expected - actual)
    extra = sorted(actual - expected)
    raise ScopeLabelError(f"{where} has missing keys {missing} and unknown keys {extra}")


def _text(value: object, where: str) -> str:
    """Require one label value to be a non-blank string.

    Args:
        value: Raw value.
        where: Location string used in error messages.

    Returns:
        The string.

    Raises:
        ScopeLabelError: If the value is not a string or is blank.
    """
    if not isinstance(value, str) or not value.strip():
        raise ScopeLabelError(f"{where} must be a non-blank string")
    return value


def _identifier(value: object, where: str) -> str:
    """Require one label value to be a canonical `kind:value` identifier.

    Args:
        value: Raw value.
        where: Location string used in error messages.

    Returns:
        The identifier.

    Raises:
        ScopeLabelError: If the value is not an identifier.
    """
    text = _text(value, where)
    if IDENTIFIER_PATTERN.fullmatch(text) is None:
        raise ScopeLabelError(f"{where} must be a canonical kind:value identifier")
    return text


def _identifiers(value: object, where: str) -> tuple[str, ...]:
    """Require one label value to be an array of canonical identifiers.

    Args:
        value: Raw value.
        where: Location string used in error messages.

    Returns:
        The identifiers, in stored order.

    Raises:
        ScopeLabelError: If the value is not an array or an entry is not an identifier.
    """
    return tuple(
        _identifier(entry, f"{where}[{position}]")
        for position, entry in enumerate(_array(value, where))
    )


def _token(value: object, where: str) -> str:
    """Require one label value to be a closed slug or identifier token.

    Args:
        value: Raw value.
        where: Location string used in error messages.

    Returns:
        The token.

    Raises:
        ScopeLabelError: If the value carries free text or whitespace.
    """
    text = _text(value, where)
    if LABEL_TOKEN_PATTERN.fullmatch(text) is None:
        raise ScopeLabelError(f"{where} must be a closed label token")
    return text


def _version(value: object, where: str) -> int:
    """Require one label value to be a positive record version.

    Args:
        value: Raw value.
        where: Location string used in error messages.

    Returns:
        The version.

    Raises:
        ScopeLabelError: If the value is not an integer at least 1 or is a boolean.
    """
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ScopeLabelError(f"{where} must be a positive integer version")
    return value


def _offset(value: object, where: str) -> int:
    """Require one label value to be a non-negative code-point offset.

    Args:
        value: Raw value.
        where: Location string used in error messages.

    Returns:
        The offset.

    Raises:
        ScopeLabelError: If the value is not an integer at least zero or is a boolean.
    """
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ScopeLabelError(f"{where} must be a non-negative integer offset")
    return value


def _facet(value: object, where: str) -> str | None:
    """Require one label facet to be absent or a closed token.

    Args:
        value: Raw value.
        where: Location string used in error messages.

    Returns:
        `None`, or the facet token.

    Raises:
        ScopeLabelError: If the value is neither absent nor a closed token.
    """
    if value is None:
        return None
    return _token(value, where)


def test_every_scope_label_resolves_in_the_frozen_learning_case() -> None:
    """The labelled case, objective, pack and citation keys all exist in the frozen registry."""
    labels = _labels()
    scope_label = labels.scope
    case = _cases().get((scope_label.case_id, scope_label.case_version))
    assert case is not None, "a stale label names a case the frozen registry does not hold"
    assert case.stage is LearningStage.LESSON
    assert case.objective_id == scope_label.objective_id
    assert case.objective_version is not None and case.objective_version >= 1
    assert case.pack is not None and case.pack.version >= 1
    # The lesson case pins the pack version, and the candidates below name snapshots that version
    # selected, so a label for another pack fails on the source-version check further down.
    assert scope_label.objective_id in _case(CURRICULUM_CASE_ID).approved_objective_ids
    source_versions = {source.source_id: source.version for source in case.source_versions}
    alternatives = _pinned_alternatives(case)
    labelled = tuple(
        (candidate.snapshot_id, candidate.span_start, candidate.span_end)
        for candidate in scope_label.citation_candidates
    )
    assert len(labelled) == len(alternatives)
    assert set(labelled) == set(alternatives), "a citation label no longer pins a stored passage"
    for candidate in scope_label.citation_candidates:
        assert candidate.snapshot_id in source_versions, (
            "a citation label names a snapshot the lesson case's pack did not select"
        )
        assert source_versions[candidate.snapshot_id] == candidate.version
        assert candidate.source_id == candidate.snapshot_id
    assert scope_label.excluded_source_id in source_versions
    assert scope_label.excluded_source_id == case.source_versions[-1].source_id, (
        "the excluded source is the lesson case's third pinned source version"
    )
    assert all(
        candidate.snapshot_id != scope_label.excluded_source_id
        for candidate in scope_label.citation_candidates
    )


def test_the_scope_admits_the_reviewed_skill_and_refuses_an_unrelated_one() -> None:
    """A reviewed mapping is permitted for its requirement version; another skill is not."""
    labels = _labels()
    scope = _scope(labels.scope)
    reviewed = _named(labels, "reviewed-mapped-skill")
    unrelated = _named(labels, "unrelated-skill")
    assert reviewed.reason is ScopeReason.REVIEWED_MAPPING
    assert unrelated.reason is ScopeReason.UNMAPPED_SKILL
    assert reviewed.requirement_key() == labels.scope.requirement
    assert reviewed.named_skill() in labels.scope.mapped_skill_ids
    assert unrelated.named_skill() not in labels.scope.mapped_skill_ids
    assert _permits(scope, reviewed)
    assert not _permits(scope, unrelated)
    assert scope.requirement_scopes[0].skill_ids == labels.scope.mapped_skill_ids
    assert not scope.permits_skill(
        labels.scope.requirement.requirement_id,
        labels.scope.requirement.version + 1,
        reviewed.named_skill(),
    )


def test_a_prerequisite_outside_the_reviewed_graph_is_refused() -> None:
    """Only an accepted reviewed edge admits a prerequisite; no edge admits none."""
    labels = _labels()
    scope = _scope(labels.scope)
    graph = _reviewed_graph(labels.scope)
    reviewed = _named(labels, "reviewed-prerequisite")
    unreviewed = _named(labels, "unreviewed-prerequisite")
    dependent = labels.scope.mapped_skill_ids[0]
    assert reviewed.reason is ScopeReason.REVIEWED_EDGE
    assert unreviewed.reason is ScopeReason.NO_REVIEWED_EDGE
    assert graph.prerequisites_of(dependent) == (reviewed.named_skill(),)
    assert graph.prerequisites_of(reviewed.named_skill()) == ()
    assert _permits(scope, reviewed)
    assert not _permits(scope, unreviewed)
    assert not scope.permits_prerequisite(dependent)
    without_graph = build_inference_scope(
        requirements=(_requirement(labels.scope),),
        objective_ids=(labels.scope.objective_id,),
        excluded_source_ids=(labels.scope.excluded_source_id,),
    )
    assert without_graph.requirement_scopes[0].prerequisite_skill_ids == ()
    assert not without_graph.permits_prerequisite(reviewed.named_skill())
    curriculum = _case(CURRICULUM_CASE_ID)
    assert any(
        edge.before_objective_id == labels.scope.objective_id
        for edge in curriculum.prerequisite_edges
    ), "the lesson objective is a dependency in the frozen curriculum chain"


def test_an_unreviewed_graph_is_refused_rather_than_narrowed() -> None:
    """A graph still awaiting review refuses the whole scope instead of contributing edges."""
    labels = _labels()
    proposed = _reviewed_graph(labels.scope, status=KnowledgeStatus.PENDING_REVIEW)
    with pytest.raises(ContractValidationError) as raised:
        build_inference_scope(
            requirements=(_requirement(labels.scope),),
            objective_ids=(labels.scope.objective_id,),
            excluded_source_ids=(labels.scope.excluded_source_id,),
            graph=proposed,
        )
    error = raised.value
    assert error.code is ErrorCode.INVALID_DOCUMENT
    message = str(error)
    assert "reviewed, accepted graph" in message
    assert "cannot widen the allowlist" in message


def test_both_pinned_citation_alternatives_are_permitted_and_keep_canonical_order() -> None:
    """Both acceptable passages are permitted, and input order never changes the scope."""
    labels = _labels()
    primary, secondary = labels.scope.citation_candidates
    shuffled = _scope(labels.scope, candidates=(_cite(secondary), _cite(primary)))
    ordered = _scope(labels.scope)
    assert shuffled == ordered
    assert shuffled.citation_candidates == (_cite(primary), _cite(secondary))
    assert shuffled.citation_candidates == tuple(
        sorted(shuffled.citation_candidates, key=_canonical_key)
    )
    for sample_id in ("valid-alternative-primary", "valid-alternative-secondary"):
        sample = _named(labels, sample_id)
        assert sample.reason is ScopeReason.EXACT_CANDIDATE
        assert _permits(ordered, sample)
    # A second build from the labels' own order is equal again, so canonical order never depends
    # on the order a caller happened to supply.
    assert _scope(labels.scope) == ordered


def test_a_wrong_source_version_or_shifted_span_is_refused() -> None:
    """A re-versioned or re-spanned key is another key, never a near match."""
    labels = _labels()
    scope = _scope(labels.scope)
    primary_key = labels.scope.citation_candidates[0]
    primary = _cite(primary_key)
    wrong_version = _named(labels, "wrong-source-version")
    shifted = _named(labels, "shifted-span")
    assert wrong_version.reason is ScopeReason.VERSION_MISMATCH
    assert shifted.reason is ScopeReason.NOT_A_CANDIDATE
    assert wrong_version.citation_key() == dataclasses.replace(
        primary_key, version=primary_key.version + 1
    )
    assert shifted.citation_key() == dataclasses.replace(
        primary_key,
        span_start=primary_key.span_start + 1,
        span_end=primary_key.span_end + 1,
    )
    assert not _permits(scope, wrong_version)
    assert not _permits(scope, shifted)
    assert not scope.permits_citation(dataclasses.replace(primary, version=primary.version + 1))
    assert not scope.permits_citation(
        dataclasses.replace(
            primary,
            span_start=primary.span_start + 1,
            span_end=primary.span_end + 1,
        )
    )


def test_an_excluded_passage_is_never_permitted() -> None:
    """An excluded source stays out even at an exactly matching version and span."""
    labels = _labels()
    scope = _scope(labels.scope)
    primary = _cite(labels.scope.citation_candidates[0])
    excluded = _named(labels, "excluded-passage")
    key = excluded.citation_key()
    assert excluded.reason is ScopeReason.EXCLUDED_SOURCE
    assert key.source_id == labels.scope.excluded_source_id
    assert key.snapshot_id == labels.scope.excluded_source_id
    assert dataclasses.replace(
        primary, source_id=key.source_id, snapshot_id=key.snapshot_id
    ) == _cite(key)
    assert not _permits(scope, excluded)
    assert scope.excluded_source_ids == (labels.scope.excluded_source_id,)
    with_excluded = _scope(labels.scope, candidates=(primary, _cite(key)))
    assert _cite(key) not in with_excluded.citation_candidates
    assert with_excluded.permits_citation(primary)
    assert not with_excluded.permits_citation(_cite(key))
    assert with_excluded.excluded_source_ids == (labels.scope.excluded_source_id,)


def test_the_limited_learning_case_still_reports_the_existing_limited_outcome() -> None:
    """An unsupported claim keeps the frozen limited path instead of a new one."""
    limited = _case(LIMITED_CASE_ID)
    outcome = run_scripted_stage(limited)
    assert outcome.case_id == LIMITED_CASE_ID
    assert outcome.stage is LearningStage.SOURCE_PACK
    assert outcome.outcome is StageOutcomeKind.LIMITED
    assert limited.expectation is not None
    assert outcome.limitations == limited.expectation.limitations
    assert outcome.limitations, "a limited outcome states the coverage it could not reach"


def test_the_labels_carry_no_source_text_or_learner_data() -> None:
    """Every label token is an identifier, version, offset or closed word, never prose."""
    document = _read_document()
    assert set(document) == DOCUMENT_KEYS
    assert document["document"] == DOCUMENT_NAME
    assert document["schema_version"] == SCHEMA_VERSION
    assert document["synthetic"] is True
    assert document["created_at"] == FIXTURE_TIMESTAMP
    notes = _text(document["notes"], "labels.notes")
    assert "fixture pins, not measurements" in notes
    assert PRIVATE_TEXT_PATTERN.search(notes) is None
    payload: Mapping[str, object] = {"scope": document["scope"], "samples": document["samples"]}
    for key in _walk_keys(payload):
        assert key not in FORBIDDEN_KEYS, f"the labels carry a field named {key}"
    for location, value in _walk_strings(payload, "labels"):
        assert LABEL_TOKEN_PATTERN.fullmatch(value) is not None, (
            f"{location} carries free text; labels hold identifiers, versions, offsets and closed "
            "reason words only"
        )
        assert PRIVATE_TEXT_PATTERN.search(value) is None
