"""Read-only loader for the frozen evaluation scenarios under `evaluations/`.

D-08 and ADR-003 fix `evaluations/` as the reviewed fixture root; `backend/tests/fixtures/` holds
only unit-level JSON, so gold labels and reviewed scenario content can never sit on the runtime
path by accident. This module turns one scenario directory into typed inputs and proves the content
is the bytes the manifest froze. It is developer, evaluation and fixture-research tooling: the
composition root can load the seed corpus through it once when fixture search mode is configured,
no operation reads a fixture file per request, and it opens no file for writing.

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

Seed corpus: X.07 adds `corpus.json`, a versioned objective corpus validated here as
`ObjectiveCorpus`: four objective packs built from the frozen `LearningObjective` and
`LessonSourcePack` contracts plus the labelled questions a retrieval evaluation asks. The
corpus-level counts and every file hash are pinned in
`evaluations/manifests/corpus.<scenario>.v<n>.json`, which `check_fixtures` verifies in the same
read-only pass as a scenario manifest. Nothing about the corpus is written, fetched or rendered: it
is reviewed repository data, and the reduced size against LKRES §10 is stated in the document and
its manifest rather than implied away.

Fixture research corpus: the same verified scenario is the material a fixture-mode pack research
run answers from. `research_corpus` resolves every snapshot the corpus packs pin to the source
document the loader read, proves that document's digest is the content hash the snapshot recorded,
and returns the `CorpusSource` records the engine's fixture adapter proposes. The composition root
builds that adapter once from this result, so a learner request never opens a fixture file, fetches
a locator or invents a passage.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import MappingProxyType
from typing import Annotated, Final, Literal, Self, cast

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from roleward.engine.contracts.ids import CANONICAL_SLUG_PATTERN, PackId, SourceId, SpanId
from roleward.engine.contracts.journey import JourneyConstraints
from roleward.engine.contracts.notebook import Citation, LessonSourcePack
from roleward.engine.contracts.planning import LearningObjective
from roleward.engine.contracts.sources import (
    SourceSnapshot,
    SourceSpan,
    normalise_content_hash,
    normalise_source_text,
)
from roleward.engine.ports.store import canonical_json_bytes, payload_content_hash
from roleward.engine.runtime.notebook import CorpusSource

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

#: Objective-corpus document inside a scenario directory. One file, versioned by its own `version`.
CORPUS_FILENAME: Final[str] = "corpus.json"

#: Document type an `ObjectiveCorpus` accepts.
CORPUS_DOCUMENT: Final[Literal["roleward.objective-corpus"]] = "roleward.objective-corpus"

#: The only objective-corpus document version this loader understands.
CORPUS_DOCUMENT_VERSION: Final[int] = 1

#: Scenario directory of the committed seed objective corpus (X.07).
SEED_CORPUS_SCENARIO: Final[str] = "i2-i4"

#: Document type a corpus registry manifest accepts.
CORPUS_MANIFEST_DOCUMENT: Final[Literal["roleward.objective-corpus-manifest"]] = (
    "roleward.objective-corpus-manifest"
)

#: Per-corpus manifest schema, versioned by file name so a second format needs a new file.
CORPUS_SCHEMA_FILENAME: Final[str] = "corpus.v1.json"

#: Reviewed knowledge-document manifest under `manifests/` that pins the graph document (I5).
GRAPH_MANIFEST_FILENAME: Final[str] = "knowledge_graph.v1.json"

#: Reviewed knowledge-document manifest under `manifests/` that pins the goal templates (I5).
GOAL_TEMPLATES_MANIFEST_FILENAME: Final[str] = "goal_templates.v1.json"

#: The two reviewed knowledge-document manifests, each with the field naming its document file.
#:
#: Ordered so a run reports the graph before the templates, and so the count of manifests this pass
#: verifies is one value rather than a number kept in step by hand.
KNOWLEDGE_DOCUMENT_MANIFESTS: Final[tuple[tuple[str, str], ...]] = (
    (GRAPH_MANIFEST_FILENAME, "graph_file"),
    (GOAL_TEMPLATES_MANIFEST_FILENAME, "templates_file"),
)

#: Directory a knowledge document is committed in: beside the `roleward.engine` package.
ENGINE_DOCUMENT_DIRECTORY: Final[Path] = Path(__file__).resolve().parents[1] / "engine"

#: Document type markers the two knowledge documents declare, mirrored from their own loaders.
#:
#: Repeated here as literals rather than imported, because `roleward.dev` reads the documents as
#: frozen bytes: importing a loader to compare a marker would parse the document twice and let a
#: loader change silence a manifest drift.
GRAPH_DOCUMENT: Final[str] = "roleward.knowledge-graph"
GOAL_TEMPLATES_DOCUMENT: Final[str] = "roleward.goal-templates"

#: A corpus registry file name: `corpus.<scenario>.v<version>.json` under `manifests/`.
#:
#: The schema file `corpus.v1.json` deliberately does not match: a registry names the scenario it
#: registers between the type and the version, so a schema can never be discovered as data.
CORPUS_MANIFEST_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^corpus\.(?P<scenario>[a-z0-9][a-z0-9-]*)\.v(?P<version>[1-9][0-9]*)\.json$"
)


#: Label a retrieval question carries: what a correct answer may assume of the corpus.
class CorpusCase(StrEnum):
    """The four corpus situations an evaluation question exercises (LKRES §10).

    Attributes:
        ADEQUATE: The pack answers the question, so no research or qualification is needed
            (LK-01).
        MISSING: No passage covers the question, so the answer must abstain or report a limit
            (LK-02).
        CONFLICTING: Two selected passages disagree, so the answer must qualify which one applies
            (LK-04).
        VERSION_SENSITIVE: The answer depends on a named version, so a passage that applies to
            another version is a near miss rather than support (LK-04 version alignment).
    """

    ADEQUATE = "adequate"
    MISSING = "missing"
    CONFLICTING = "conflicting"
    VERSION_SENSITIVE = "version_sensitive"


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
        CORPUS: `corpus.json`, the objective corpus and its labelled questions as
            `ObjectiveCorpus`; the packs inside it are E1/E2 contracts, so an objective or a
            coverage facet cannot drift from the shape the engine validates.
        ANSWER: `answers/<name>.txt`, one assessment answer keyed by `<name>`.
        SOURCE: `sources/<name>.md`, one source passage keyed by `<name>`.
    """

    JOB = "job.txt"
    CANDIDATE = "candidate.txt"
    CONSTRAINTS = "constraints.json"
    REVIEW_CORRECTIONS = "review-corrections.json"
    PACK = "pack.json"
    CITATIONS = "citations.json"
    CORPUS = "corpus.json"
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


#: Free text in a corpus document: a domain, a question, a rationale, a reviewer note.
CorpusText = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Fixture-local key of one corpus question: lowercase words joined by single hyphens.
#:
#: Not a D-04 identifier. D-04 defines no `question:` prefix (finding F-03), and a question is
#: evaluation-only data rather than a record any runtime operation mints, so it carries a plain
#: reviewable slug instead of an invented identifier grammar.
CorpusQuestionKey = Annotated[
    str, StringConstraints(pattern=rf"^{CANONICAL_SLUG_PATTERN}$", max_length=64)
]


class LkresCorpusTarget(BaseModel):
    """The corpus size LKRES §10 proposes, recorded beside what this seed actually carries.

    LKRES §10 asks for at least twelve objective packs (four per domain), twenty-four tutor
    questions including eight insufficient, conflicting or version-sensitive ones, and labelled
    supporting and irrelevant passages across three domains. The numbers live in the document and
    its manifest so a reader can see the seed is smaller instead of inferring coverage it has not
    got.

    Attributes:
        packs: Objective packs the full LKRES §10 corpus proposes.
        questions: Tutor questions it proposes.
        domains: Source domains it proposes.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    packs: int = Field(ge=1, strict=True)
    questions: int = Field(ge=1, strict=True)
    domains: int = Field(ge=1, strict=True)


class CorpusCaseCounts(BaseModel):
    """How many questions of each corpus case a seed carries.

    Each member is the count of one `CorpusCase`, and all four are present even when a count is
    zero, so a reader cannot mistake an absent key for a case the corpus covers.

    Attributes:
        adequate: Questions an adequate pack answers.
        missing: Questions no selected passage covers.
        conflicting: Questions whose selected passages disagree.
        version_sensitive: Questions whose answer depends on a named version.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    adequate: int = Field(ge=0, strict=True)
    missing: int = Field(ge=0, strict=True)
    conflicting: int = Field(ge=0, strict=True)
    version_sensitive: int = Field(ge=0, strict=True)


class CorpusActualCounts(BaseModel):
    """What one seed corpus actually contains, recomputed by `check_fixtures`.

    Attributes:
        packs: Objective packs in the corpus document.
        questions: Labelled questions in the corpus document.
        passages: Exact passages in the citation manifest.
        domains: Domains the corpus document declares.
        cases: Question counts per corpus case.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    packs: int = Field(ge=1, strict=True)
    questions: int = Field(ge=1, strict=True)
    passages: int = Field(ge=1, strict=True)
    domains: int = Field(ge=1, strict=True)
    cases: CorpusCaseCounts


class CorpusPack(BaseModel):
    """One objective pack of the seed corpus: an objective, a frozen pack and its passages.

    Both records are already frozen contracts, so a corpus entry cannot restate them loosely:
    `LearningObjective` carries the observable action and the evidence criteria, and
    `LessonSourcePack` carries the objective version, the coverage facets, the selected snapshots
    and the passages that support each facet. `notes` records why the passages this pack did not
    select are still in the corpus, for example a superseded or version-mismatched source kept for
    a precision label.

    Attributes:
        pack: Frozen source pack, including its coverage and unresolved facets.
        objective: The objective the pack teaches, with its observable criteria.
        notes: Reviewer note about selection, exclusions or known gaps.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    pack: LessonSourcePack
    objective: LearningObjective
    notes: CorpusText

    @model_validator(mode="after")
    def _pack_teaches_the_objective_beside_it(self) -> Self:
        """Require the pack and objective identifiers to describe the same objective version.

        Returns:
            The validated pack unchanged.

        Raises:
            ValueError: If the pack names another objective or another objective version. A
                coverage report is computed against one objective version, so a pack paired with a
                different objective would claim coverage it was never checked for (LKRES §3).
        """
        if self.pack.objective_id != self.objective.id:
            raise ValueError(
                f"pack {self.pack.id} names objective {self.pack.objective_id} but carries "
                f"objective {self.objective.id}; a corpus pack must pair one objective with the "
                "pack built for it (LKRES §3)."
            )
        if self.pack.objective_version != self.objective.version:
            raise ValueError(
                f"pack {self.pack.id} was built for objective version "
                f"{self.pack.objective_version} but the corpus objective is version "
                f"{self.objective.version}; coverage is computed against one objective version, "
                "so the two must agree (LKRES §3)."
            )
        return self


class CorpusQuestion(BaseModel):
    """One labelled retrieval question of the seed corpus.

    A question names the pack it belongs to and the passages a correct answer may rely on
    (`supporting_passage_ids`) and must not rely on (`irrelevant_passage_ids`). The second list is
    what makes retrieval precision assertable: a near miss that shares vocabulary with the question
    is recorded as irrelevant instead of being left unlabelled.

    Attributes:
        key: Fixture-local slug, unique in the document.
        pack_id: Pack the question belongs to; it must be one of the corpus packs.
        question: The question text, as an assessor would ask it.
        case: Which corpus situation the question exercises.
        target_version: Version the question asks about, required for `version_sensitive` and
            absent otherwise, so a version label is never implied by prose alone.
        supporting_passage_ids: Passages that support a correct answer, each once.
        irrelevant_passage_ids: Passages that look related but must not be cited, each once and
            disjoint from the supporting ones.
        rationale: Why the support and irrelevance labels were given, for the reviewer.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    key: CorpusQuestionKey
    pack_id: PackId
    question: CorpusText
    case: CorpusCase
    target_version: CorpusText | None = None
    supporting_passage_ids: tuple[SpanId, ...] = ()
    irrelevant_passage_ids: tuple[SpanId, ...] = ()
    rationale: CorpusText

    @model_validator(mode="after")
    def _labels_match_the_case(self) -> Self:
        """Require each case to carry exactly the labels it can be scored against.

        Returns:
            The validated question unchanged.

        Raises:
            ValueError: If a passage is repeated or labelled both supporting and irrelevant, if an
                adequate or version-sensitive question has no support, if a missing question claims
                support, if a conflicting question names fewer than two supporting passages, or if
                `target_version` disagrees with the case.
        """
        support = set(self.supporting_passage_ids)
        irrelevant = set(self.irrelevant_passage_ids)
        if len(support) != len(self.supporting_passage_ids):
            raise ValueError(f"question {self.key} lists a supporting passage twice")
        if len(irrelevant) != len(self.irrelevant_passage_ids):
            raise ValueError(f"question {self.key} lists an irrelevant passage twice")
        if support & irrelevant:
            raise ValueError(
                f"question {self.key} labels a passage both supporting and irrelevant; precision "
                "is only assertable when one label applies."
            )
        if self.case is CorpusCase.ADEQUATE and not support:
            raise ValueError(
                f"adequate question {self.key} names no supporting passage; LK-01 expects an "
                "adequate pack to answer it."
            )
        if self.case is CorpusCase.MISSING and support:
            raise ValueError(
                f"missing question {self.key} names a supporting passage; LK-02 expects no "
                "passage to cover it."
            )
        if self.case is CorpusCase.CONFLICTING and len(support) < 2:
            raise ValueError(
                f"conflicting question {self.key} names fewer than two supporting passages; "
                "LK-04 needs two sources that disagree."
            )
        if self.case is CorpusCase.VERSION_SENSITIVE:
            if not support:
                raise ValueError(
                    f"version-sensitive question {self.key} names no supporting passage."
                )
            if self.target_version is None:
                raise ValueError(
                    f"version-sensitive question {self.key} names no target version; LK-04 "
                    "version alignment is only checkable against a named version."
                )
        elif self.target_version is not None:
            raise ValueError(
                f"question {self.key} names target version {self.target_version!r} but its case "
                f"is {self.case.value}; a target version belongs to a version-sensitive question."
            )
        return self


class ObjectiveCorpus(BaseModel):
    """The seed objective corpus: four packs, their labelled questions and its stated size.

    The corpus is reviewed repository data, not a wire payload, so its version lives in its own
    `version` field and file (`corpus.json`) rather than in a schema literal. It is closed and
    frozen like every contract this repository validates: an unknown field, a repeated pack or
    question identity, a question pointing at an absent pack, or support that the pack's own
    coverage does not claim is an error rather than a comment nobody reads.

    Attributes:
        format: Document type, always `roleward.objective-corpus`.
        version: Document version; the file is re-versioned rather than edited in place.
        domains: Source domains the corpus covers, at least one.
        lkres_target: The size LKRES §10 proposes, so the gap is visible in the data.
        coverage_statement: Honest prose statement of what the seed does and does not cover.
        packs: Objective packs, at least one.
        questions: Labelled retrieval questions, at least one.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    format: Literal["roleward.objective-corpus"]
    version: Literal[1]
    domains: tuple[CorpusText, ...] = Field(min_length=1)
    lkres_target: LkresCorpusTarget
    coverage_statement: CorpusText
    packs: tuple[CorpusPack, ...] = Field(min_length=1)
    questions: tuple[CorpusQuestion, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _identities_and_references_are_consistent(self) -> Self:
        """Require unique identities, resolvable pack references and coverage-backed support.

        Returns:
            The validated corpus unchanged.

        Raises:
            ValueError: If a pack, objective or question identity repeats, if a declared pack has
                no question, if a question names a pack that is not declared, or if a supporting
                passage is absent from that pack's coverage. The last rule is what keeps a label
                from claiming support the pack never established (LKRES §3, §7).
        """
        pack_ids = [entry.pack.id for entry in self.packs]
        if len(set(pack_ids)) != len(pack_ids):
            raise ValueError("the corpus declares one pack per pack identifier")
        objective_ids = [entry.objective.id for entry in self.packs]
        if len(set(objective_ids)) != len(objective_ids):
            raise ValueError("the corpus declares one pack per objective identifier")
        keys = [entry.key for entry in self.questions]
        if len(set(keys)) != len(keys):
            raise ValueError("the corpus declares one question per question key")

        covered = {
            entry.pack.id: {
                span_id for facet in entry.pack.coverage.facets for span_id in facet.passage_ids
            }
            for entry in self.packs
        }
        referenced = {entry.pack_id for entry in self.questions}
        missing_pack = sorted(set(pack_ids) - referenced)
        if missing_pack:
            raise ValueError(
                f"pack {missing_pack[0]} has no labelled question; every seed pack is exercised "
                "or it does not belong in the corpus."
            )
        for question in self.questions:
            if question.pack_id not in covered:
                raise ValueError(
                    f"question {question.key} names pack {question.pack_id}, which the corpus "
                    "does not declare."
                )
            unsupported = sorted(set(question.supporting_passage_ids) - covered[question.pack_id])
            if unsupported:
                raise ValueError(
                    f"question {question.key} labels passage {unsupported[0]} as supporting, "
                    f"but pack {question.pack_id} coverage does not name it; a label cannot "
                    "claim support the pack never established (LKRES §3, §7)."
                )
        return self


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


class CorpusManifest(BaseModel):
    """Validated corpus registry under `evaluations/manifests/`, mirroring `corpus.v1.json`.

    A scenario manifest freezes one scenario directory. The seed corpus also needs a review record
    of what it is: how many packs, passages and questions it carries, which LKRES §10 size it is
    measured against, where its honest reduction statement lives, and the digest of the corpus
    payload and passage set. That record sits beside the split registry rather than inside the
    scenario, and `check_fixtures` verifies it: every file the scenario directory holds, including
    `manifest.json`, appears once with its exact bytes and SHA-256, the counts are recomputed, and
    both derived hashes are recomputed from validated records.

    Attributes:
        format: Document type, always `roleward.objective-corpus-manifest`.
        version: Registry version; the file name carries it.
        scenario: Scenario directory the registry describes, by plain directory name.
        created_at: When the seed was frozen, with a timezone so the instant is unambiguous.
        files: Every file in the scenario directory keyed by path, including `manifest.json`.
        lkres_target: The LKRES §10 proposed size the seed is measured against.
        actual: What the seed actually carries, recomputed during verification.
        corpus_hash: SHA-256 over the validated corpus payload's canonical JSON bytes.
        passage_set_hash: SHA-256 over the canonical JSON of the sorted passage records.
        coverage_statement: Honest prose statement copied from the corpus document.
        synthetic: Always `True`; a corpus that is not synthetic is not a fixture corpus.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    format: Literal["roleward.objective-corpus-manifest"]
    version: int = Field(ge=1, strict=True)
    scenario: str = Field(pattern=rf"^{CANONICAL_SLUG_PATTERN}$")
    created_at: AwareDatetime
    lkres_target: LkresCorpusTarget
    actual: CorpusActualCounts
    corpus_hash: str = Field(pattern=SHA256_PATTERN)
    passage_set_hash: str = Field(pattern=SHA256_PATTERN)
    coverage_statement: CorpusText
    files: Mapping[str, ManifestFile] = Field(min_length=1)
    synthetic: Literal[True]

    @field_validator("synthetic", mode="before")
    @classmethod
    def _require_json_true(cls, value: object) -> object:
        """Require the JSON literal `true`, exactly as a scenario manifest does.

        Args:
            value: Raw parsed value of the `synthetic` field.

        Returns:
            The unchanged value, so the `Literal[True]` annotation still performs its own check.

        Raises:
            ValueError: If the value is not the boolean `True`. A truthy stand-in such as `1`
                would pass lax coercion while the committed schema says `const: true`.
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
        corpus: `corpus.json` as `ObjectiveCorpus`, or `None` when the scenario carries no seed
            corpus. Its packs and questions are typed records, not parsed JSON, so a label and the
            coverage it relies on are validated together.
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
    corpus: ObjectiveCorpus | None
    answers: Mapping[str, str]
    sources: Mapping[str, str]
    unknown_entries: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FixtureCheck:
    """Outcome of verifying every scenario under one evaluations root.

    Attributes:
        scenarios: Number of scenario directories found, including any that failed verification.
        problems: Sorted problem descriptions; empty when every scenario is frozen and intact. The
            list also carries a corpus registry failure, because a registry that disagrees with the
            scenario it registers is the same kind of drift as a changed fixture hash.
    """

    scenarios: int
    problems: tuple[str, ...]

    @property
    def status(self) -> str:
        """Return `"clean"` or `"drift"` for the machine-readable summary line."""
        return "drift" if self.problems else "clean"


@dataclass(frozen=True, slots=True)
class KnowledgeDocumentCheck:
    """Outcome of verifying the reviewed knowledge-document manifests under one root.

    Attributes:
        manifests: Number of knowledge-document manifests found, whether or not they verified.
        problems: Sorted problem descriptions; empty when each manifest pins the exact bytes and
            counts of the document it registers.
    """

    manifests: int
    problems: tuple[str, ...]

    @property
    def status(self) -> str:
        """Return `"clean"` or `"drift"` for the machine-readable summary line."""
        return "drift" if self.problems else "clean"


@dataclass(frozen=True, slots=True)
class CorpusCheck:
    """Outcome of verifying every corpus registry under one evaluations root.

    Attributes:
        manifests: Number of `manifests/corpus.<scenario>.v<n>.json` registries found.
        problems: Sorted problem descriptions; empty when every registry's file hashes, counts and
            derived hashes agree with the scenario it registers.
    """

    manifests: int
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
        hold, and that the reviewed knowledge-document manifests pin their documents.

    Notes:
        One failing scenario does not stop the walk: each scenario is loaded independently, so one
        run reports every scenario that drifted. A file directly under `scenarios/` — `.gitkeep`
        included — is a problem, because that directory holds scenario directories only. Corpus
        registries and the reviewed graph and goal-template manifests under `manifests/` are
        verified in the same pass, and a failure there is reported as a problem rather than raised:
        a drifted manifest must fail the command, not abort the rest of the verification.
    """
    scenarios_root = scenarios_directory(root)
    names = discover_scenarios(root) if scenarios_root.is_dir() else ()
    problems: list[str] = []
    for name in names:
        try:
            load_scenario(name, root=root)
        except FixtureError as error:
            problems.append(str(error))
    if scenarios_root.is_dir():
        for path in sorted(scenarios_root.iterdir()):
            if not path.is_dir():
                problems.append(f"{SCENARIOS_DIRECTORY}/{path.name}: is not a scenario directory")
    problems.extend(check_corpus_manifests(root).problems)
    problems.extend(check_knowledge_document_manifests(root).problems)
    return FixtureCheck(scenarios=len(names), problems=tuple(sorted(problems)))


def check_knowledge_document_manifests(root: Path | None = None) -> KnowledgeDocumentCheck:
    """Verify the reviewed knowledge-document manifests under one evaluations root.

    Two I5 documents are reviewed data a start-up path serves: the prerequisite and specialisation
    graph, and the goal templates. Each is pinned by a manifest under `manifests/` that records the
    document's exact bytes and the counts it holds, so this pass answers one question per document:
    are the bytes the ones a reviewer hashed, and does the manifest still describe what they say?

    Args:
        root: Evaluations root holding `manifests/`; `None` means this checkout's `evaluations/`.
            An absent `manifests/` directory is no manifests rather than an error.

    Returns:
        The number of knowledge-document manifests found and every problem, sorted. Empty problems
        mean each named document exists, its byte count and SHA-256 match the committed bytes
        exactly, and its total, per-type and per-basis-or-priority counts agree with the document.

    Notes:
        Nothing is written, repaired or recomputed into a file: a mismatch is reported, and
        refreshing a pinned hash after an approved change stays a reviewed edit to the manifest.
        An absent `manifests/` directory is zero manifests rather than an error, exactly as the
        corpus pass treats it, so a synthetic root that carries no reviewed manifests is clean; once
        that directory exists, a manifest it lacks is reported, because a reviewed document nothing
        pins has no byte record at all.
    """
    manifests_root = (DEFAULT_EVALUATIONS_ROOT if root is None else root) / MANIFESTS_DIRECTORY
    if not manifests_root.is_dir():
        return KnowledgeDocumentCheck(manifests=0, problems=())
    problems: list[str] = []
    for name, field in KNOWLEDGE_DOCUMENT_MANIFESTS:
        try:
            _verify_knowledge_document_manifest(manifests_root, name, field)
        except FixtureError as error:
            problems.append(str(error))
    return KnowledgeDocumentCheck(
        manifests=len(KNOWLEDGE_DOCUMENT_MANIFESTS), problems=tuple(sorted(problems))
    )


def _verify_knowledge_document_manifest(manifests_root: Path, name: str, field: str) -> None:
    """Prove one knowledge-document manifest still pins the document it registers.

    Args:
        manifests_root: `evaluations/manifests` of the root under verification.
        name: Manifest file name, for example `knowledge_graph.v1.json`.
        field: Manifest field naming the document file that manifest pins.

    Raises:
        FixtureError: If the manifest is missing, unreadable, not a JSON object, lacks the file,
            byte-count, digest or count fields this pass reads, names a document file that is absent
            or named in another directory, records a byte count or digest that differs from the
            committed document, or records counts that disagree with the document's own totals.

    Notes:
        The document is located beside the `roleward.engine` package rather than beside the
        evaluations root, because that is where the reviewer committed it and where the engine's
        own loader reads it. The manifest's own `version` and `notes` are review metadata this pass
        does not interpret; the document's content decides the counts.
    """
    label = f"{MANIFESTS_DIRECTORY}/{name}"
    document_path = _knowledge_document_path(manifests_root, name, field, label)
    if not document_path.is_file():
        # A manifest for a document that is not in the tree is drift in both directions: the bytes
        # it pins do not exist, so nothing it records can be checked.
        raise FixtureError(
            f"{label}: names {document_path.name}, which no committed engine document provides"
        )
    manifest = _knowledge_manifests_json(manifests_root / name, label)
    data = document_path.read_bytes()
    recorded_bytes = _manifest_integer(manifest, "bytes", label)
    if recorded_bytes != len(data):
        raise FixtureError(
            f"{label}: records {recorded_bytes} bytes but {document_path.name} is {len(data)} bytes"
        )
    recorded_digest = _manifest_text(manifest, "sha256", label)
    digest = hashlib.sha256(data).hexdigest()
    if recorded_digest != digest:
        raise FixtureError(
            f"{label}: sha256 mismatch; manifest records {recorded_digest} but "
            f"{document_path.name} is {digest}"
        )
    counts = _document_counts(name, label, document_path.name, data)
    recorded_counts = manifest.get("counts")
    if not isinstance(recorded_counts, dict):
        raise FixtureError(f"{label}: counts is not a JSON object; the manifest pins none")
    _require_recorded_counts(label, cast("dict[str, object]", recorded_counts), counts)


def _knowledge_document_path(manifests_root: Path, name: str, field: str, label: str) -> Path:
    """Resolve the engine document one knowledge-document manifest pins.

    Args:
        manifests_root: `evaluations/manifests` of the root under verification.
        name: Manifest file name, whose field names the document file.
        field: Manifest field naming the document file.
        label: Manifest path used in every message.

    Returns:
        The path of the committed document beside the `roleward.engine` package.

    Raises:
        FixtureError: If the manifest is unreadable or not a JSON object, or its file field is not a
            plain file name inside `roleward/engine`. A path in the field is refused so a manifest
            cannot point the check at a document outside the reviewed tree.
    """
    manifest = _knowledge_manifests_json(manifests_root / name, label)
    document_name = _manifest_text(manifest, field, label)
    parts = PurePosixPath(document_name.replace("\\", "/")).parts
    if len(parts) != 1 or document_name in {".", ".."}:
        raise FixtureError(
            f"{label}: {field} is {document_name!r}, which is not one file name; a reviewed "
            "document is committed beside the engine package."
        )
    return ENGINE_DOCUMENT_DIRECTORY / document_name


def _knowledge_manifests_json(path: Path, label: str) -> dict[str, object]:
    """Read one knowledge-document manifest as a JSON object.

    Args:
        path: Manifest path under `evaluations/manifests/`.
        label: Manifest path used in every message.

    Returns:
        The parsed manifest object, so the pass can read the fields it pins.

    Raises:
        FixtureError: If the file is missing or unreadable, a symbolic link, not UTF-8 JSON, or not
            a JSON object. A link is refused for the same reason a scenario refuses one: the hashed
            bytes would otherwise live outside the reviewed tree.
    """
    if path.is_symlink():
        raise FixtureError(f"{label}: symbolic links are not allowed in a frozen fixture set")
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise FixtureError(f"{label}: cannot be read: {error}") from error
    try:
        parsed: object = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise FixtureError(f"{label}: is not valid UTF-8 JSON: {error}") from error
    if not isinstance(parsed, dict):
        raise FixtureError(f"{label}: is not a JSON object")
    return cast("dict[str, object]", parsed)


def _manifest_integer(manifest: Mapping[str, object], field: str, label: str) -> int:
    """Read one integer field a knowledge-document manifest pins.

    Args:
        manifest: Parsed manifest object.
        field: Field name to read.
        label: Manifest path used in every message.

    Returns:
        The pinned value.

    Raises:
        FixtureError: If the field is absent or is not an integer. A count recorded as text or as a
            float cannot be compared with the document's own total.
    """
    value = manifest.get(field)
    if isinstance(value, bool) or not isinstance(value, int):
        raise FixtureError(f"{label}: {field} is not an integer; the manifest pins no usable value")
    return value


def _manifest_text(manifest: Mapping[str, object], field: str, label: str) -> str:
    """Read one non-empty text field a knowledge-document manifest pins.

    Args:
        manifest: Parsed manifest object.
        field: Field name to read.
        label: Manifest path used in every message.

    Returns:
        The pinned text.

    Raises:
        FixtureError: If the field is absent, not text, or blank.
    """
    value = manifest.get(field)
    if not isinstance(value, str) or not value.strip():
        raise FixtureError(
            f"{label}: {field} is not non-empty text; the manifest pins no usable value"
        )
    return value


def _document_counts(name: str, label: str, filename: str, data: bytes) -> Mapping[str, int]:
    """Recompute the counts one knowledge-document manifest must record, from its document.

    Args:
        name: Manifest file name, which decides which document and count shape this is.
        label: Manifest path used in every message.
        filename: Document file name, used in every message.
        data: The document's committed bytes.

    Returns:
        The flattened count map a manifest records: the document's own total, plus one count per
        relation type and basis for the graph, or per goal type and priority for the templates. The
        keys are the document's own keys, so this function turns the document's own flattened count
        map into the nested map the manifest writes.

    Raises:
        FixtureError: If the bytes are not UTF-8 JSON, are not the document type this manifest
            registers, or are not a valid reviewed document as its own loader reads it.
    """
    document = _knowledge_manifests_json_bytes(filename, data)
    expected_document = (
        GRAPH_DOCUMENT if name == GRAPH_MANIFEST_FILENAME else GOAL_TEMPLATES_DOCUMENT
    )
    if document.get("document") != expected_document:
        raise FixtureError(
            f"{label}: {filename} declares document {document.get('document')!r}, not "
            f"{expected_document!r}; the manifest registers another document."
        )
    return _flattened_counts(name, label, filename, document)


def _knowledge_manifests_json_bytes(filename: str, data: bytes) -> dict[str, object]:
    """Parse one committed knowledge document as a JSON object.

    Args:
        filename: Document file name, used in every message.
        data: The document's committed bytes.

    Returns:
        The parsed document object.

    Raises:
        FixtureError: If the bytes are not UTF-8 JSON or are not a JSON object.
    """
    try:
        parsed: object = json.loads(data)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise FixtureError(f"{filename}: is not valid UTF-8 JSON: {error}") from error
    if not isinstance(parsed, dict):
        raise FixtureError(f"{filename}: is not a JSON object")
    return cast("dict[str, object]", parsed)


def _flattened_counts(
    name: str, label: str, filename: str, document: Mapping[str, object]
) -> Mapping[str, int]:
    """Count the edges of a graph document, or the templates and targets of a template document.

    Args:
        name: Manifest file name, which decides which document type this is.
        label: Manifest path used in every message.
        filename: Document file name, used in every message.
        document: Parsed knowledge document.

    Returns:
        The flattened counts: `edges`, `by_type.<type>`, `by_basis.<basis>` for the graph, or
        `templates`, `by_type.<type>`, `targets` and `by_priority.<priority>` for the templates.

    Raises:
        FixtureError: If the list the document is counted over is absent or is not a JSON array, or
            an item is not a JSON object carrying the fields that are counted.
    """
    if name == GRAPH_MANIFEST_FILENAME:
        items = _document_list(document, "edges", label, filename)
        # Each edge contributes one count for its relation type and one for its basis, so a reviewer
        # reading the manifest sees how many structural edges of each kind are served.
        counts: dict[str, int] = {"edges": len(items)}
        for position, edge in enumerate(items):
            relation = _manifest_text(edge, "type", f"{label}: edge {position}")
            basis = _manifest_text(edge, "basis", f"{label}: edge {position}")
            counts[f"by_type.{relation}"] = counts.get(f"by_type.{relation}", 0) + 1
            counts[f"by_basis.{basis}"] = counts.get(f"by_basis.{basis}", 0) + 1
        return MappingProxyType(dict(sorted(counts.items())))
    templates = _document_list(document, "templates", label, filename)
    template_counts: dict[str, int] = {"templates": len(templates), "targets": 0}
    for position, template in enumerate(templates):
        goal_type = _manifest_text(template, "type", f"{label}: template {position}")
        template_counts[f"by_type.{goal_type}"] = template_counts.get(f"by_type.{goal_type}", 0) + 1
        targets = _document_list(template, "targets", f"{label}: template {position}", filename)
        for target_position, target in enumerate(targets):
            priority = _manifest_text(
                target, "priority", f"{label}: template {position} target {target_position}"
            )
            template_counts[f"by_priority.{priority}"] = (
                template_counts.get(f"by_priority.{priority}", 0) + 1
            )
            template_counts["targets"] += 1
    return MappingProxyType(dict(sorted(template_counts.items())))


def _document_list(
    container: Mapping[str, object], field: str, label: str, filename: str
) -> tuple[dict[str, object], ...]:
    """Read one list of JSON objects a knowledge document is counted over.

    Args:
        container: Parsed document or template object holding the list.
        field: Field name of the list.
        label: Manifest path or position description used in every message.
        filename: Document file name, used in every message.

    Returns:
        The list items, each narrowed to a JSON object.

    Raises:
        FixtureError: If the field is absent or is not a JSON array, or an item is not a JSON
            object.
    """
    value = container.get(field)
    if not isinstance(value, list):
        raise FixtureError(f"{label}: {filename} {field} is not a JSON array")
    items: list[dict[str, object]] = []
    for position, item in enumerate(cast("list[object]", value)):
        if not isinstance(item, dict):
            raise FixtureError(f"{label}: {filename} {field} item {position} is not a JSON object")
        items.append(cast("dict[str, object]", item))
    return tuple(items)


def _require_recorded_counts(
    label: str, recorded: Mapping[str, object], actual: Mapping[str, int]
) -> None:
    """Require a manifest's recorded counts to be exactly the document's own counts.

    Args:
        label: Manifest path used in every message.
        recorded: The `counts` object the manifest records, whose group values nest one level.
        actual: The flattened counts the document holds.

    Raises:
        FixtureError: If a recorded total, group count or nested count differs from the document's
            own value, or the manifest records no count for one the document holds. A missing count
            is drift in the same way a wrong one is: the manifest would then pin less than the
            document states.
    """
    flattened = _flatten(recorded, label)
    missing = sorted(set(actual) - set(flattened))
    if missing:
        raise FixtureError(
            f"{label}: records no {missing[0]} count; the document holds "
            f"{actual[missing[0]]}, so the manifest pins less than the document states"
        )
    for key in sorted(flattened):
        if flattened[key] != actual.get(key):
            raise FixtureError(
                f"{label}: records {flattened[key]} for {key} but the document holds "
                f"{actual.get(key)}"
            )


def _flatten(recorded: Mapping[str, object], label: str) -> Mapping[str, int]:
    """Flatten a manifest's nested count groups into the loader's own count keys.

    Args:
        recorded: The `counts` object a manifest records; a group value is a nested object.
        label: Manifest path used in every message.

    Returns:
        Read-only map from a `by_<group>.<value>` key, or a plain total key, to its integer count.
        A group is already named `by_<kind>` in the manifest, so a nested count keeps that name and
        gains only the member it counts.

    Raises:
        FixtureError: If a count is not an integer or a group is not a JSON object, which would make
            the pinned value uncomparable with the document's own total.
    """
    flattened: dict[str, int] = {}
    for key, value in recorded.items():
        if isinstance(value, dict):
            for nested_key, nested in cast("dict[str, object]", value).items():
                if isinstance(nested, bool) or not isinstance(nested, int):
                    raise FixtureError(f"{label}: counts.{key}.{nested_key} is not an integer")
                flattened[f"{key}.{nested_key}"] = nested
            continue
        if isinstance(value, bool) or not isinstance(value, int):
            raise FixtureError(f"{label}: counts.{key} is not an integer")
        flattened[key] = value
    return MappingProxyType(dict(sorted(flattened.items())))


def corpus_manifest_paths(root: Path | None = None) -> tuple[Path, ...]:
    """List the corpus registry files under one evaluations root, sorted by name.

    Args:
        root: Evaluations root to inspect; `None` means this checkout's `evaluations/`.

    Returns:
        Paths whose name matches `corpus.<scenario>.v<version>.json`. The committed schema
        `corpus.v1.json` does not match, so a shape document can never be read as data. An absent
        `manifests/` directory is no registries rather than an error.
    """
    manifests_root = (DEFAULT_EVALUATIONS_ROOT if root is None else root) / MANIFESTS_DIRECTORY
    if not manifests_root.is_dir():
        return ()
    return tuple(
        path
        for path in sorted(manifests_root.iterdir())
        if path.is_file() and CORPUS_MANIFEST_PATTERN.fullmatch(path.name) is not None
    )


def check_corpus_manifests(root: Path | None = None) -> CorpusCheck:
    """Verify every corpus registry against the scenario it registers, without writing anything.

    Args:
        root: Evaluations root holding `manifests/` and `scenarios/`; `None` means this checkout's
            `evaluations/`.

    Returns:
        The number of registries found and every problem, sorted. For each registry the file name's
        scenario and version must agree with the document, every file in the scenario directory
        (including `manifest.json`) must appear once at its exact byte count and SHA-256, the
        declared counts must equal the corpus and citation content, and the corpus and passage-set
        hashes must be the recomputed values.

    Notes:
        One drifted registry does not stop the walk. A registry is a review record, so a mismatch
        is reported and never repaired here; recomputing a hash after an approved change stays a
        reviewed edit to the committed manifest.
    """
    paths = corpus_manifest_paths(root)
    problems: list[str] = []
    for path in paths:
        try:
            _verify_corpus_manifest(path, root)
        except FixtureError as error:
            problems.append(str(error))
    return CorpusCheck(manifests=len(paths), problems=tuple(sorted(problems)))


def corpus_content_hash(corpus: ObjectiveCorpus) -> str:
    """Return the deterministic SHA-256 of one validated corpus document.

    Args:
        corpus: Validated `ObjectiveCorpus`.

    Returns:
        Sixty-four lowercase hexadecimal characters over C2's canonical JSON bytes of the contract
        payload. No path, clock or platform value reaches the hash, so two processes that parse the
        same document compute the same value.
    """
    return payload_content_hash(corpus.model_dump(mode="json"))


def passage_set_hash(passages: Mapping[SpanId, SourceSpan]) -> str:
    """Return the deterministic SHA-256 of a passage set, keyed by span ID.

    Args:
        passages: Validated passages keyed by the span ID they are addressed by.

    Returns:
        Sixty-four lowercase hexadecimal characters over the canonical JSON bytes of the records in
        sorted span-ID order. A re-typed or re-offset passage changes the value; the order the
        records were read in does not.
    """
    payload = {span_id: passages[span_id].model_dump(mode="json") for span_id in sorted(passages)}
    return payload_content_hash(payload)


#: The single byte that separates a stored canonical corpus document from its canonical form.
#:
#: `packs.py` states the same rule for `pack.json`: the canonical encoder emits no newline and a
#: text file ends with one, so the stored fixture is the canonical bytes plus exactly this byte. The
#: constant is repeated here rather than imported because `roleward.dev.packs` imports this module.
CORPUS_JSON_TERMINATOR: Final[bytes] = b"\n"


def _load_corpus_registry(path: Path, root: Path | None) -> CorpusManifest:
    """Read and shape-validate one corpus registry file.

    Args:
        path: Registry path under `evaluations/manifests/`.
        root: Evaluations root the registry belongs to, for consistent messages.

    Returns:
        The validated registry.

    Raises:
        FixtureError: If the path is a symbolic link, the file cannot be read, the bytes are not
            UTF-8 JSON, the document does not match `corpus.v1.json`, or the file name's scenario
            and version disagree with the document.
    """
    label = f"{MANIFESTS_DIRECTORY}/{path.name}"
    match = CORPUS_MANIFEST_PATTERN.fullmatch(path.name)
    if match is None:  # pragma: no cover - the caller selected the path by this pattern
        raise FixtureError(f"{label}: is not a corpus registry file name")
    if path.is_symlink():
        raise FixtureError(f"{label}: symbolic links are not allowed in a frozen fixture set")
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise FixtureError(f"{label}: cannot be read: {error}") from error
    document = _parse_json(label, label, raw)
    try:
        manifest = CorpusManifest.model_validate(document)
    except ValidationError as error:
        raise FixtureError(
            f"{label}: does not match {CORPUS_SCHEMA_FILENAME}: {_summarise_validation(error)}"
        ) from error
    if manifest.scenario != match["scenario"]:
        raise FixtureError(
            f"{label}: file name registers scenario {match['scenario']!r} but the document names "
            f"{manifest.scenario!r}"
        )
    if manifest.version != int(match["version"]):
        raise FixtureError(
            f"{label}: file name carries version {match['version']} but the document names "
            f"{manifest.version}"
        )
    return manifest


def _verify_corpus_manifest(path: Path, root: Path | None) -> None:
    """Prove one corpus registry still describes the scenario it registers.

    Args:
        path: Registry path under `evaluations/manifests/`.
        root: Evaluations root the registry belongs to.

    Raises:
        FixtureError: If the registry is not a valid `corpus.v1.json` document, its scenario does
            not load or carries no corpus, its counts or target disagree with the corpus, either
            derived hash differs from the recomputed value, the file set is not exactly the
            scenario's files, a recorded byte count or digest differs, or the stored corpus is not
            its canonical serialisation plus one newline.

    Notes:
        Verification re-loads the scenario through `load_scenario`, so a registry never becomes a
        second path around the scenario manifest: the bytes read here are the bytes that passed the
        scenario's own hash, path-safety and file-set checks.
    """
    label = f"{MANIFESTS_DIRECTORY}/{path.name}"
    manifest = _load_corpus_registry(path, root)
    scenario = load_scenario(manifest.scenario, root=root)
    corpus = scenario.corpus
    if corpus is None:
        raise FixtureError(
            f"{label}: scenario {manifest.scenario} carries no {CORPUS_FILENAME}; a corpus "
            "registry must register a corpus document."
        )

    if manifest.lkres_target != corpus.lkres_target:
        raise FixtureError(
            f"{label}: LKRES target disagrees with {CORPUS_FILENAME}; the registry must measure "
            "the seed against the size the corpus document names."
        )
    if manifest.coverage_statement != corpus.coverage_statement:
        raise FixtureError(
            f"{label}: coverage statement disagrees with {CORPUS_FILENAME}; the registry must "
            "state the same reduced corpus size the document states."
        )

    expected = _corpus_counts(corpus, scenario.passages)
    if manifest.actual != expected:
        raise FixtureError(
            f"{label}: records {_counts_text(manifest.actual)} but the corpus holds "
            f"{_counts_text(expected)}; the registry must say what the seed actually contains."
        )

    corpus_hash = corpus_content_hash(corpus)
    if manifest.corpus_hash != corpus_hash:
        raise FixtureError(
            f"{label}: corpus_hash records {manifest.corpus_hash} but the validated corpus is "
            f"{corpus_hash}"
        )
    passages_hash = passage_set_hash(scenario.passages)
    if manifest.passage_set_hash != passages_hash:
        raise FixtureError(
            f"{label}: passage_set_hash records {manifest.passage_set_hash} but the citation "
            f"manifest is {passages_hash}"
        )

    _require_corpus_files(manifest, scenario, label)
    stored = (scenario.directory / CORPUS_FILENAME).read_bytes()
    canonical = canonical_json_bytes(corpus.model_dump(mode="json")) + CORPUS_JSON_TERMINATOR
    if stored != canonical:
        raise FixtureError(
            f"{manifest.scenario}: {CORPUS_FILENAME}: is not its canonical serialisation plus "
            "one trailing newline; a determinism claim is only meaningful over the canonical "
            "bytes the hash covers."
        )


def _corpus_counts(
    corpus: ObjectiveCorpus, passages: Mapping[SpanId, SourceSpan]
) -> CorpusActualCounts:
    """Recompute what one corpus contains from its validated records.

    Args:
        corpus: Validated corpus document.
        passages: Validated passage records of the scenario's citation manifest.

    Returns:
        The counts a corpus registry must record: packs, questions, passages, domains and the four
        question-case totals.
    """
    cases = CorpusCaseCounts(
        adequate=sum(1 for entry in corpus.questions if entry.case is CorpusCase.ADEQUATE),
        missing=sum(1 for entry in corpus.questions if entry.case is CorpusCase.MISSING),
        conflicting=sum(1 for entry in corpus.questions if entry.case is CorpusCase.CONFLICTING),
        version_sensitive=sum(
            1 for entry in corpus.questions if entry.case is CorpusCase.VERSION_SENSITIVE
        ),
    )
    return CorpusActualCounts(
        packs=len(corpus.packs),
        questions=len(corpus.questions),
        passages=len(passages),
        domains=len(corpus.domains),
        cases=cases,
    )


def _counts_text(counts: CorpusActualCounts) -> str:
    """Render corpus counts as one compact phrase for a drift message.

    Args:
        counts: Counts recorded by a registry or recomputed from the corpus.

    Returns:
        A deterministic phrase naming every count, including zero case totals, so a reader sees
        which figure disagreed without reading the manifest.
    """
    cases = counts.cases
    return (
        f"packs={counts.packs}, questions={counts.questions}, passages={counts.passages}, "
        f"domains={counts.domains}, adequate={cases.adequate}, missing={cases.missing}, "
        f"conflicting={cases.conflicting}, version_sensitive={cases.version_sensitive}"
    )


def _require_corpus_files(
    manifest: CorpusManifest,
    scenario: ScenarioInputs,
    label: str,
) -> None:
    """Require the registry to hash exactly the files the scenario directory holds.

    Args:
        manifest: Validated corpus registry.
        scenario: The scenario that registry registers, already verified against its own manifest.
        label: Registry path used in every message.

    Raises:
        FixtureError: If `manifest.json` is not registered, a registered file is absent, a present
            file is unregistered, or a registered byte count or SHA-256 differs from the file.

    Notes:
        A corpus registry is the one place that also hashes `manifest.json`, because the scenario
        manifest cannot hash itself. Both directions of the file-set rule are checked, exactly as
        `_require_manifest_matches_disk` checks them for a scenario: a registry that silently
        stopped hashing a file would be as misleading as one that hashed a file nobody reads.
    """
    scenarios_root = scenario.directory.parent
    present = _present_files(scenario.scenario_id, scenario.directory)
    present[MANIFEST_FILENAME] = scenario.directory / MANIFEST_FILENAME
    if MANIFEST_FILENAME not in manifest.files:
        raise FixtureError(
            f"{label}: does not register {MANIFEST_FILENAME}; every scenario file includes the "
            "manifest the scenario hashes cannot cover."
        )
    missing = sorted(set(manifest.files) - set(present))
    if missing:
        raise FixtureError(
            f"{label}: {missing[0]}: registered but missing from scenario {scenario.scenario_id}"
        )
    unlisted = sorted(set(present) - set(manifest.files))
    if unlisted:
        raise FixtureError(
            f"{label}: {unlisted[0]}: present in scenario {scenario.scenario_id} but not "
            "registered; every scenario file must be hashed."
        )
    for entry in sorted(manifest.files):
        path = (
            present[MANIFEST_FILENAME]
            if entry == MANIFEST_FILENAME
            else _entry_path(scenario.scenario_id, scenario.directory, scenarios_root, entry)
        )
        _verified_bytes(scenario.scenario_id, entry, path, manifest.files[entry])


def _objective_corpus(scenario_id: str, entry: str, data: bytes) -> ObjectiveCorpus:
    """Validate one `corpus.json` as the seed objective corpus.

    Args:
        scenario_id: Scenario directory name, used in the failure message.
        entry: Scenario-relative path of the file, used in the failure message.
        data: Verified file bytes.

    Returns:
        The validated corpus, whose packs and questions are contract records rather than parsed
        JSON.

    Raises:
        FixtureError: If the bytes are not UTF-8 JSON, the document type or version is not the one
            this loader understands, a pack or question does not match its record, or a label
            claims support the pack's own coverage does not name.

    Notes:
        Shape and document-level consistency only. Whether a supporting passage exists in the
        citation manifest and quotes its snapshot is a cross-file fact the invariant tests own, so
        the loader does not become a second place to change when that policy moves.
    """
    document = _parse_json(scenario_id, entry, data)
    try:
        corpus = ObjectiveCorpus.model_validate(document)
    except ValidationError as error:
        raise FixtureError(
            f"{scenario_id}: {entry}: does not match the objective corpus shape: "
            f"{_summarise_validation(error)}"
        ) from error
    return corpus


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


def research_corpus(
    scenario_id: str = SEED_CORPUS_SCENARIO, *, root: Path | None = None
) -> tuple[CorpusSource, ...]:
    """Load every reviewed source of one frozen seed corpus for fixture-mode research.

    Args:
        scenario_id: Scenario directory name under `scenarios/`; the committed X.07 corpus by
            default, never a path.
        root: Evaluations root to read; `None` means this checkout's `evaluations/`.

    Returns:
        One `CorpusSource` per snapshot the corpus packs pin, ordered by snapshot identifier. Each
        carries the snapshot version a citation resolves against and the exact document text the
        loader verified, so a fixture research run reads no file of its own.

    Raises:
        FixtureError: If the scenario carries no seed corpus, a pinned snapshot is absent from its
            citation manifest, a snapshot names no source document the loader typed, or a document's
            digest disagrees with the content hash the snapshot recorded. A fixture research corpus
            that cannot prove those facts would let a candidate cite text the reviewed corpus never
            froze, so it is refused instead.
    """
    inputs = load_scenario(scenario_id, root=root)
    corpus = inputs.corpus
    if corpus is None:
        raise FixtureError(f"{scenario_id}: the scenario carries no seed objective corpus")
    pinned = _corpus_snapshot_ids(scenario_id, inputs)
    snapshots = {snapshot.id: snapshot for snapshot in inputs.snapshots}
    sources: list[CorpusSource] = []
    for snapshot_id in sorted(pinned):
        snapshot = snapshots.get(snapshot_id)
        if snapshot is None:
            raise FixtureError(
                f"{scenario_id}: the corpus pins {snapshot_id}, which the citation manifest does "
                "not capture"
            )
        stem = _source_stem(snapshot_id, snapshot.locator)
        text = inputs.sources.get(stem)
        if text is None:
            raise FixtureError(
                f"{scenario_id}: {snapshot_id} names no source document the loader typed under "
                f"sources/{stem}.md"
            )
        normalised = normalise_source_text(text)
        digest = hashlib.sha256(normalised.encode("utf-8")).hexdigest()
        # The registry records the digest as `sha256:<hex>` and the engine compares bare hex; the
        # contract's normaliser is the single boundary between the two forms here.
        if normalise_content_hash(snapshot.content_hash) != digest:
            raise FixtureError(
                f"{scenario_id}: the text of {snapshot_id} is not the content the snapshot "
                "recorded, so its exact passage could not be pinned"
            )
        sources.append(CorpusSource(snapshot=snapshot, text=normalised))
    return tuple(sources)


def _corpus_snapshot_ids(scenario_id: str, inputs: ScenarioInputs) -> frozenset[SourceId]:
    """Return every snapshot the corpus packs select or cite as coverage evidence.

    Args:
        scenario_id: Scenario directory name, used in the failure message.
        inputs: Verified scenario inputs whose corpus and passages are typed records.

    Returns:
        The snapshot identifiers the corpus pins, so a source the packs never select or cite stays
        out of the fixture research corpus.

    Raises:
        FixtureError: If a coverage facet names a passage the citation manifest does not hold, which
            means the corpus and the fixtures disagree.
    """
    corpus = inputs.corpus
    if corpus is None:  # pragma: no cover - the caller proves this before asking
        raise FixtureError(f"{scenario_id}: the scenario carries no seed objective corpus")
    pinned: set[SourceId] = set()
    for entry in corpus.packs:
        pinned.update(entry.pack.selected_snapshot_ids)
        for facet in entry.pack.coverage.facets:
            for span_id in facet.passage_ids:
                passage = inputs.passages.get(span_id)
                if passage is None:
                    raise FixtureError(
                        f"{scenario_id}: the corpus cites passage {span_id}, which the citation "
                        "manifest does not hold"
                    )
                pinned.add(passage.snapshot_id)
    return frozenset(pinned)


def _source_stem(snapshot_id: SourceId, locator: str) -> str:
    """Return the `sources/<stem>.md` name one snapshot locator names.

    Args:
        snapshot_id: Snapshot identifier, used in the failure message.
        locator: Snapshot locator as the citation manifest recorded it.

    Returns:
        The file name without its `.md` suffix, which is how the loader keys decoded source text.

    Raises:
        FixtureError: If the locator does not name a scenario-relative `sources/<stem>.md` file,
            because then no verified source text belongs to the snapshot.
    """
    parts = PurePosixPath(locator.replace("\\", "/")).parts
    name = parts[-1] if parts else ""
    if len(parts) < 2 or parts[-2] != SOURCES_DIRECTORY or not name.endswith(SOURCE_SUFFIX):
        raise FixtureError(
            f"the locator of {snapshot_id} is not a sources/<name>.md document of the scenario"
        )
    return name[: -len(SOURCE_SUFFIX)]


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
    if entry == KnownInput.CORPUS.value:
        return KnownInput.CORPUS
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
    corpus: ObjectiveCorpus | None = None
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
            case KnownInput.CORPUS:
                corpus = _objective_corpus(scenario_id, entry, data)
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
        corpus=corpus,
        answers=MappingProxyType(answers),
        sources=MappingProxyType(sources),
        unknown_entries=tuple(unknown),
    )
