"""Machine-checked evidence for the X.07 seed objective corpus and its passage fixtures.

X.07 seeds objective packs across three domains (backend engineering, GPU accelerator engineering
and game engineering), exact source passages, twenty-four labelled retrieval questions and the
corpus registry that pins every hash. This module is the gate that keeps that content reviewable:

* the corpus loads through the read-only fixture loader as twelve contract-valid packs, each with
  an objective, observable criteria and the passages its own coverage claims;
* every passage is the exact slice of the stored source text, its snapshot hash matches the file
  bytes, and its access and reuse states permit storage;
* each passage is one whole section-body paragraph, so the X.04 passage index can chunk the source
  at its heading and paragraph boundaries without re-splitting a citation span;
* the twenty-four questions carry the labelled supporting and irrelevant passages the four cases
  need (ten adequate, five missing, five conflicting, four version-sensitive), and every label
  resolves to a real passage;
* the corpus registry under `evaluations/manifests/` hashes every scenario file including
  `manifest.json`, recomputes the counts, the corpus digest and the passage-set digest, and states
  honestly that this seed is smaller than the LKRES §10 proposal;
* a changed byte, a stale registry hash or a missing file is rejected instead of silently accepted,
  and verifying the seed writes nothing.

Scope: synthetic, offline repository data only. Nothing here fetches, renders or calls a model, and
the mutation probes work on a copy under `tmp_path` so a red test never edits the repository.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Final, cast

import pytest

from roleward.dev import fixtures
from roleward.dev.fixtures import (
    CORPUS_FILENAME,
    CORPUS_SCHEMA_FILENAME,
    MANIFEST_FILENAME,
    MANIFESTS_DIRECTORY,
    SHA256_PATTERN,
    CorpusCase,
    CorpusManifest,
    CorpusQuestion,
    FixtureError,
    ObjectiveCorpus,
    check_corpus_manifests,
    check_fixtures,
    corpus_content_hash,
    corpus_manifest_paths,
    discover_scenarios,
    load_scenario,
    passage_set_hash,
)
from roleward.engine.contracts.enums import CoverageState
from roleward.engine.contracts.notebook import LessonSourcePackStatus
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceSpan,
    normalise_source_text,
)
from roleward.engine.ports.store import canonical_json_bytes

#: The seed-corpus scenario directory and its identity in the corpus registry.
SCENARIO_ID: Final[str] = "i2-i4"

#: The one corpus registry this checkout must carry.
REGISTRY_FILENAME: Final[str] = "corpus.i2-i4.v1.json"

#: Objective identifiers the packs must cover, one per required objective pack.
EXPECTED_OBJECTIVES: Final[frozenset[str]] = frozenset(
    {
        "objective:api-reliability-under-retry",
        "objective:cuda-kernel-launch-indexing",
        "objective:cuda-shared-memory-tiling",
        "objective:dependency-injection-lifetime-safety",
        "objective:distributed-lease-safety",
        "objective:game-fixed-step-loop",
        "objective:game-frame-time-budget",
        "objective:game-input-latency",
        "objective:game-object-lifecycle",
        "objective:gpu-issue-slot-analysis",
        "objective:gpu-kernel-cost-model",
        "objective:request-idempotency",
    }
)

#: Question totals the corpus must carry: twenty-four questions across the four corpus cases.
EXPECTED_CASES: Final[Mapping[CorpusCase, int]] = {
    CorpusCase.ADEQUATE: 10,
    CorpusCase.MISSING: 5,
    CorpusCase.CONFLICTING: 5,
    CorpusCase.VERSION_SENSITIVE: 4,
}

#: The section-body heading whose following paragraph every passage must exactly occupy.
GUIDANCE_HEADING: Final[str] = "## 2. Guidance"

#: The version-mismatched applicability each version-sensitive question must be able to reject.
EXPECTED_VERSION_MISMATCH: Final[Mapping[str, str]] = {
    "version-sensitive-cuda-toolkit-6-launch": "synthetic compute toolkit 5.0",
    "version-sensitive-di-framework-8": "synthetic dependency-injection framework 9.0",
    "version-sensitive-distributed-lease-v2": "synthetic lease protocol 1",
    "version-sensitive-game-input-engine-4": "synthetic engine version 3",
}

#: One `Synthetic <topic> note <CODE>: <title>` heading, which names the synthetic locator code.
NOTE_HEADING_PATTERN: Final[str] = r"^Synthetic [a-z-]+ note (?P<code>[A-Z]+-[0-9]{2}): "

#: Repository fixture roots, resolved from this file so no working directory is assumed.
EVALUATIONS_ROOT: Final[Path] = fixtures.DEFAULT_EVALUATIONS_ROOT
SCENARIO_DIRECTORY: Final[Path] = EVALUATIONS_ROOT / fixtures.SCENARIOS_DIRECTORY / SCENARIO_ID
REGISTRY_PATH: Final[Path] = EVALUATIONS_ROOT / MANIFESTS_DIRECTORY / REGISTRY_FILENAME

#: Files the corpus registry must name besides the scenario's own manifest.
CORPUS_DOCUMENT_FILES: Final[tuple[str, ...]] = ("citations.json", CORPUS_FILENAME)


def _scenario() -> fixtures.ScenarioInputs:
    """Load the seed corpus through the read-only loader and require its corpus document.

    Returns:
        The verified scenario inputs with a non-empty corpus.

    Raises:
        AssertionError: If the scenario carries no `corpus.json`.
    """
    scenario = load_scenario(SCENARIO_ID)
    assert scenario.corpus is not None, "the seed scenario must carry corpus.json"
    return scenario


def _registry() -> CorpusManifest:
    """Read and validate the committed corpus registry.

    Returns:
        The validated registry document.

    Raises:
        AssertionError: If the repository does not carry exactly the one registry this seed needs.
    """
    assert REGISTRY_PATH.is_file(), REGISTRY_PATH
    return CorpusManifest.model_validate_json(REGISTRY_PATH.read_bytes())


def _snapshots(scenario: fixtures.ScenarioInputs) -> dict[str, SourceSnapshot]:
    """Index the scenario's source snapshots by identifier, requiring each once.

    Args:
        scenario: Verified seed scenario.

    Returns:
        Snapshot ID to snapshot.

    Raises:
        AssertionError: If a snapshot identifier repeats.
    """
    indexed = {snapshot.id: snapshot for snapshot in scenario.snapshots}
    assert len(indexed) == len(scenario.snapshots), "snapshot identifiers must be unique"
    return indexed


def _source_text(scenario: fixtures.ScenarioInputs, snapshot: SourceSnapshot) -> str:
    """Return the normalised text of the source file one snapshot locates.

    Args:
        scenario: Verified seed scenario.
        snapshot: Snapshot whose locator names `sources/<name>.md`.

    Returns:
        The UTF-8 text with line endings normalised, the offset space a span addresses.

    Raises:
        AssertionError: If the locator does not name a source file the scenario loaded.
    """
    assert snapshot.locator.startswith(f"evaluations/scenarios/{SCENARIO_ID}/sources/"), (
        snapshot.locator
    )
    stem = PurePosixPath(snapshot.locator).stem
    assert stem in scenario.sources, snapshot.locator
    return normalise_source_text(scenario.sources[stem])


def _snapshot_for(
    scenario: fixtures.ScenarioInputs,
    snapshots: Mapping[str, SourceSnapshot],
    passage: SourceSpan,
) -> SourceSnapshot:
    """Return the snapshot one passage belongs to.

    Args:
        scenario: Verified seed scenario, kept for the assertion message.
        snapshots: Snapshot index for this scenario.
        passage: Passage whose `snapshot_id` must resolve.

    Returns:
        The snapshot the passage quotes.

    Raises:
        AssertionError: If the passage names a snapshot the citation manifest does not carry.
    """
    assert passage.snapshot_id in snapshots, (scenario.scenario_id, passage.snapshot_id)
    return snapshots[passage.snapshot_id]


def _passages_for_snapshot(
    scenario: fixtures.ScenarioInputs, snapshot_id: str
) -> tuple[SourceSpan, ...]:
    """Return every passage the citation manifest stores for one snapshot.

    Args:
        scenario: Verified seed scenario.
        snapshot_id: Snapshot whose passages are wanted.

    Returns:
        Passages quoting that snapshot, in span-ID order.
    """
    return tuple(
        scenario.passages[span_id]
        for span_id in sorted(scenario.passages)
        if scenario.passages[span_id].snapshot_id == snapshot_id
    )


def _question_passage_ids(question: CorpusQuestion) -> set[str]:
    """Return every passage identifier one question labels.

    Args:
        question: Validated question.

    Returns:
        The union of supporting and irrelevant passage IDs.
    """
    return set(question.supporting_passage_ids) | set(question.irrelevant_passage_ids)


def _reverse_entries(value: object) -> object:
    """Rebuild a JSON value with every object's keys in the opposite order.

    Args:
        value: JSON-shaped value: objects, arrays and scalars.

    Returns:
        The same content with every mapping's insertion order reversed and every array's order
        kept. Two mappings with different insertion orders compare equal, so a caller inspects the
        key sequence to prove the rebuild actually reordered anything.
    """
    if isinstance(value, dict):
        mapping = cast("dict[str, object]", value)
        return {key: _reverse_entries(mapping[key]) for key in reversed(list(mapping))}
    if isinstance(value, list):
        return [_reverse_entries(item) for item in cast("list[object]", value)]
    return value


def _file_state(root: Path) -> dict[Path, tuple[bytes, int]]:
    """Snapshot every file under a root by relative path, content and modification time.

    Args:
        root: Directory to snapshot.

    Returns:
        Relative path to `(bytes, mtime in nanoseconds)`, so both a write and a rewrite are visible.
    """
    return {
        path.relative_to(root): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in root.rglob("*")
        if path.is_file()
    }


def _copied_evaluations_root(tmp_path: Path) -> Path:
    """Copy the evaluations tree so a mutation probe never edits the repository.

    Args:
        tmp_path: Pytest's private test directory.

    Returns:
        The copied evaluations root.
    """
    root = tmp_path / "evaluations"
    shutil.copytree(EVALUATIONS_ROOT, root)
    return root


def test_corpus_loads_packs_with_objectives_criteria_and_passages() -> None:
    """The corpus holds packs, each naming its objective, criteria and supporting passages."""
    scenario = _scenario()
    corpus = scenario.corpus
    assert corpus is not None

    assert len(corpus.packs) == 12
    assert {entry.objective.id for entry in corpus.packs} == EXPECTED_OBJECTIVES
    assert len({entry.pack.id for entry in corpus.packs}) == 12
    statuses = [entry.pack.status for entry in corpus.packs]
    assert statuses.count(LessonSourcePackStatus.READY) == 6
    assert statuses.count(LessonSourcePackStatus.LIMITED) == 6

    for entry in corpus.packs:
        assert entry.objective.evidence_criteria, entry.objective.id
        assert entry.objective.observable_action.strip(), entry.objective.id
        assert entry.notes.strip(), entry.pack.id
        assert entry.pack.selected_snapshot_ids, entry.pack.id
        covered = [
            facet for facet in entry.pack.coverage.facets if facet.status is CoverageState.COVERED
        ]
        assert covered, f"{entry.pack.id} must name the facets its passages cover"
        covered_snapshots = {
            scenario.passages[span_id].snapshot_id
            for facet in entry.pack.coverage.facets
            for span_id in facet.passage_ids
        }
        assert covered_snapshots == set(entry.pack.selected_snapshot_ids), entry.pack.id
        if entry.pack.status is LessonSourcePackStatus.LIMITED:
            assert entry.pack.explanation, entry.pack.id
            assert entry.pack.unresolved_facets or entry.pack.reasons, entry.pack.id
        else:
            assert entry.pack.explanation is None, entry.pack.id
            assert not entry.pack.unresolved_facets, entry.pack.id
            assert not entry.pack.reasons, entry.pack.id


def test_every_passage_is_an_exact_slice_of_its_hashed_source() -> None:
    """Each passage quotes the stored text, and its snapshot hash covers the source file."""
    scenario = _scenario()
    snapshots = _snapshots(scenario)
    assert len(scenario.passages) >= 24
    assert len(scenario.passages) == len(snapshots) == len(scenario.snapshots)

    for span_id, passage in scenario.passages.items():
        snapshot = _snapshot_for(scenario, snapshots, passage)
        text = _source_text(scenario, snapshot)
        assert text[passage.start : passage.end] == passage.excerpt, span_id
        passage.verify_excerpt(text)

        source_file = SCENARIO_DIRECTORY / "sources" / f"{PurePosixPath(snapshot.locator).stem}.md"
        raw = source_file.read_bytes()
        assert snapshot.content_hash == f"sha256:{hashlib.sha256(raw).hexdigest()}", span_id
        assert passage.locator, span_id

    for snapshot in scenario.snapshots:
        assert snapshot.access_state is SourceAccessState.AVAILABLE
        assert snapshot.reuse_policy is SourceReusePolicy.PERMITTED
        assert snapshot.visibility.value == "shared"
        assert snapshot.applicability.strip()


def test_every_passage_is_one_whole_section_body_so_the_index_cannot_split_it() -> None:
    """Each passage is exactly one Guidance section body, the boundary the passage index chunks at.

    X.04's derived index chunks an authorised source at heading and blank-line paragraph
    boundaries. A citation span that crossed one of those boundaries could be re-split when the
    index is rebuilt, so the seed keeps each span exactly equal to one whole section body: the
    property is asserted here against the stored text rather than importing an adapter that has not
    merged into this base yet.
    """
    scenario = _scenario()
    assert len(scenario.sources) == len(scenario.snapshots) == len(scenario.passages)

    for snapshot in scenario.snapshots:
        text = _source_text(scenario, snapshot)
        passages = _passages_for_snapshot(scenario, snapshot.id)
        assert len(passages) == 1, snapshot.id
        passage = passages[0]

        headings = [line for line in text.splitlines() if line.startswith("## ")]
        assert headings == ["## 1. Scope", GUIDANCE_HEADING], snapshot.id
        heading = text.index(GUIDANCE_HEADING)
        body_start = text.index("\n\n", heading) + 2
        assert passage.start == body_start, snapshot.id
        assert passage.end == len(text.rstrip("\n")), snapshot.id
        assert "\n\n" not in passage.excerpt, snapshot.id
        assert "\n#" not in passage.excerpt, snapshot.id
        assert passage.start == 0 or text[passage.start - 1] == "\n"


def test_every_snapshot_has_a_consistent_synthetic_locator_and_title() -> None:
    """Snapshot metadata names one synthetic note consistently, with no real publisher or URL."""
    pattern = re.compile(NOTE_HEADING_PATTERN)
    scenario = _scenario()
    snapshots = _snapshots(scenario)
    seen_codes: set[str] = set()

    for snapshot in scenario.snapshots:
        text = _source_text(scenario, snapshot)
        heading = text.splitlines()[0]
        assert heading == f"# {snapshot.title}", snapshot.id
        match = pattern.match(heading.removeprefix("# "))
        assert match is not None, heading
        code = match.group("code")
        seen_codes.add(code)
        passages = _passages_for_snapshot(scenario, snapshot.id)
        assert len(passages) == 1
        assert passages[0].locator == f"{code} section 2, Guidance"
        assert snapshot.publisher == "Roleward synthetic corpus"
        assert "http://" not in snapshot.locator and "https://" not in snapshot.locator
        assert snapshot.locator.endswith(f"/sources/{PurePosixPath(snapshot.locator).stem}.md")
        assert snapshot.id == passages[0].snapshot_id

    assert len(seen_codes) == len(snapshots), "each synthetic note carries its own code"


def test_questions_cover_the_four_cases_with_the_expected_counts() -> None:
    """The questions split as six adequate, three missing, four conflicting and three versioned."""
    scenario = _scenario()
    corpus = scenario.corpus
    assert corpus is not None
    assert len(corpus.questions) == 24
    counts = {
        case: sum(1 for question in corpus.questions if question.case is case)
        for case in CorpusCase
    }
    assert counts == EXPECTED_CASES
    assert len({question.key for question in corpus.questions}) == 24
    pack_ids = {entry.pack.id for entry in corpus.packs}
    assert {question.pack_id for question in corpus.questions} == pack_ids
    for question in corpus.questions:
        assert question.question.rstrip().endswith("?"), question.key
        assert question.rationale.strip(), question.key
        if question.case is CorpusCase.VERSION_SENSITIVE:
            assert question.target_version, question.key
        else:
            assert question.target_version is None, question.key


def test_question_labels_resolve_and_support_stays_inside_the_pack() -> None:
    """Every label resolves, support stays in the pack, and every passage is labelled."""
    scenario = _scenario()
    corpus = scenario.corpus
    assert corpus is not None
    packs = {entry.pack.id: entry.pack for entry in corpus.packs}
    labelled: set[str] = set()
    for question in corpus.questions:
        assert question.irrelevant_passage_ids, question.key
        for span_id in _question_passage_ids(question):
            assert span_id in scenario.passages, (question.key, span_id)
            labelled.add(span_id)
        pack = packs[question.pack_id]
        for span_id in question.supporting_passage_ids:
            passage = scenario.passages[span_id]
            assert passage.snapshot_id in pack.selected_snapshot_ids, (question.key, span_id)
    assert labelled == set(scenario.passages), "an unlabelled passage cannot be scored"


def test_missing_and_conflicting_questions_match_the_pack_coverage() -> None:
    """A missing question names a missing facet; a conflict names that facet's whole passage set."""
    scenario = _scenario()
    corpus = scenario.corpus
    assert corpus is not None
    packs = {entry.pack.id: entry.pack for entry in corpus.packs}
    for question in corpus.questions:
        pack = packs[question.pack_id]
        facets = pack.coverage.facets
        if question.case is CorpusCase.MISSING:
            assert not question.supporting_passage_ids, question.key
            assert any(facet.status is CoverageState.MISSING for facet in facets), question.key
        if question.case is CorpusCase.CONFLICTING:
            conflicting = [facet for facet in facets if facet.status is CoverageState.CONFLICTING]
            assert len(conflicting) == 1, question.key
            assert set(question.supporting_passage_ids) == set(conflicting[0].passage_ids), (
                question.key
            )


def test_version_sensitive_questions_name_their_version_and_a_mismatch() -> None:
    """Each version question cites the target version and labels a superseded version irrelevant."""
    scenario = _scenario()
    corpus = scenario.corpus
    assert corpus is not None
    snapshots = _snapshots(scenario)
    packs = {entry.pack.id: entry.pack for entry in corpus.packs}

    versioned = [q for q in corpus.questions if q.case is CorpusCase.VERSION_SENSITIVE]
    assert {q.key for q in versioned} == set(EXPECTED_VERSION_MISMATCH)
    for question in versioned:
        target = question.target_version
        assert target is not None
        supporting = [
            _snapshot_for(scenario, snapshots, scenario.passages[span_id])
            for span_id in question.supporting_passage_ids
        ]
        assert any(target in snapshot.applicability for snapshot in supporting), question.key
        pack = packs[question.pack_id]
        assert all(
            scenario.passages[span_id].snapshot_id in pack.selected_snapshot_ids
            for span_id in question.supporting_passage_ids
        ), question.key

        mismatch = EXPECTED_VERSION_MISMATCH[question.key]
        irrelevant = [
            _snapshot_for(scenario, snapshots, scenario.passages[span_id])
            for span_id in question.irrelevant_passage_ids
        ]
        assert any(snapshot.applicability.startswith(mismatch) for snapshot in irrelevant), (
            question.key,
            mismatch,
        )
        assert any(target not in snapshot.applicability for snapshot in irrelevant), (
            f"{question.key} must label a version mismatch irrelevant"
        )


def test_corpus_registry_pins_every_scenario_file_and_recomputes_its_hashes() -> None:
    """The registry hashes every scenario file, recomputes counts and both digests, and is clean."""
    scenario = _scenario()
    corpus = scenario.corpus
    assert corpus is not None
    registry = _registry()

    present = {
        path.relative_to(SCENARIO_DIRECTORY).as_posix()
        for path in SCENARIO_DIRECTORY.rglob("*")
        if path.is_file()
    }
    assert set(registry.files) == present
    assert MANIFEST_FILENAME in registry.files
    for entry in CORPUS_DOCUMENT_FILES:
        assert entry in registry.files
    for entry, recorded in registry.files.items():
        raw = (SCENARIO_DIRECTORY / entry).read_bytes()
        assert recorded.bytes == len(raw), entry
        assert recorded.sha256 == hashlib.sha256(raw).hexdigest(), entry

    assert registry.scenario == SCENARIO_ID
    assert registry.version == 1
    assert registry.synthetic is True
    assert (
        registry.files[MANIFEST_FILENAME].sha256
        == hashlib.sha256((SCENARIO_DIRECTORY / MANIFEST_FILENAME).read_bytes()).hexdigest()
    )
    assert registry.actual.packs == len(corpus.packs) == 12
    assert registry.actual.questions == len(corpus.questions) == 24
    assert registry.actual.passages == len(scenario.passages) == 27
    assert registry.actual.domains == len(corpus.domains) == 3
    assert registry.actual.cases.adequate == 10
    assert registry.actual.cases.missing == 5
    assert registry.actual.cases.conflicting == 5
    assert registry.actual.cases.version_sensitive == 4
    assert registry.corpus_hash == corpus_content_hash(corpus)
    assert registry.passage_set_hash == passage_set_hash(scenario.passages)
    assert registry.lkres_target == corpus.lkres_target
    assert registry.coverage_statement == corpus.coverage_statement

    corpus_check = check_corpus_manifests()
    assert corpus_check.manifests == 1
    assert corpus_check.problems == ()
    outcome = check_fixtures()
    assert outcome.problems == ()
    assert SCENARIO_ID in discover_scenarios()


def test_corpus_registry_states_its_size_and_limits_against_lkres() -> None:
    """The corpus records the size it reaches and what that size still does not claim."""
    scenario = _scenario()
    corpus = scenario.corpus
    assert corpus is not None
    registry = _registry()
    statement = registry.coverage_statement

    assert corpus.lkres_target.packs == 12
    assert corpus.lkres_target.questions == 24
    assert corpus.lkres_target.domains == 3
    assert registry.actual.packs == registry.lkres_target.packs
    assert registry.actual.questions == registry.lkres_target.questions
    assert registry.actual.domains == registry.lkres_target.domains
    assert corpus.lkres_target.packs > 4
    assert "LKRES §10" in statement
    assert "twelve objective packs" in statement
    assert "twenty-four labelled questions" in statement
    assert "twenty-seven passages" in statement
    assert "three domains" in statement
    assert "twelve packs" in statement
    assert "twenty-four questions" in statement
    assert "synthetic hand-written corpus rather than a reviewed gold benchmark" in statement
    assert "no retrieval metric has been measured" in statement


def test_corpus_and_registry_hashes_are_deterministic_over_key_order() -> None:
    """Key order keeps both digests, and corpus.json is canonical bytes plus one newline."""
    scenario = _scenario()
    corpus = scenario.corpus
    assert corpus is not None

    stored = (SCENARIO_DIRECTORY / CORPUS_FILENAME).read_bytes()
    canonical = canonical_json_bytes(corpus.model_dump(mode="json")) + b"\n"
    assert stored == canonical

    document = cast(
        "dict[str, object]",
        json.loads((SCENARIO_DIRECTORY / CORPUS_FILENAME).read_bytes()),
    )
    rebuilt = cast("dict[str, object]", _reverse_entries(document))
    assert list(rebuilt) != list(document), "the probe must reorder the document keys"
    assert ObjectiveCorpus.model_validate(rebuilt).model_dump(mode="json") == corpus.model_dump(
        mode="json"
    )
    assert corpus_content_hash(corpus) == corpus_content_hash(
        ObjectiveCorpus.model_validate(rebuilt)
    )

    reversed_passages = {
        span_id: scenario.passages[span_id] for span_id in reversed(sorted(scenario.passages))
    }
    assert passage_set_hash(reversed_passages) == passage_set_hash(scenario.passages)
    pattern = re.compile(SHA256_PATTERN)
    registry = _registry()
    assert pattern.fullmatch(registry.corpus_hash)
    assert pattern.fullmatch(registry.passage_set_hash)
    assert pattern.fullmatch(corpus_content_hash(corpus))
    assert pattern.fullmatch(passage_set_hash(scenario.passages))


def test_a_changed_corpus_byte_is_rejected_and_reported_as_drift(tmp_path: Path) -> None:
    """One changed corpus byte fails the loader and `check-fixtures`, naming the file and digest."""
    root = _copied_evaluations_root(tmp_path)
    target = root / fixtures.SCENARIOS_DIRECTORY / SCENARIO_ID / CORPUS_FILENAME
    data = bytearray(target.read_bytes())
    data[0] ^= 0x01
    target.write_bytes(bytes(data))

    with pytest.raises(FixtureError) as error:
        load_scenario(SCENARIO_ID, root=root)

    message = str(error.value)
    assert SCENARIO_ID in message
    assert CORPUS_FILENAME in message
    assert "sha256 mismatch" in message
    outcome = check_fixtures(root)
    assert outcome.status == "drift"
    assert any(CORPUS_FILENAME in problem for problem in outcome.problems)

    assert check_fixtures().status == "clean", "the copy probe must not touch the repository"


def test_a_stale_registry_hash_is_rejected(tmp_path: Path) -> None:
    """A registry whose recorded corpus hash no longer matches is reported, never repaired."""
    root = _copied_evaluations_root(tmp_path)
    registry_path = root / MANIFESTS_DIRECTORY / REGISTRY_FILENAME
    document = cast("dict[str, object]", json.loads(registry_path.read_bytes()))
    document["corpus_hash"] = "0" * 64
    registry_path.write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    outcome = check_corpus_manifests(root)

    assert outcome.manifests == 1
    assert outcome.status == "drift"
    assert any("corpus_hash" in problem for problem in outcome.problems)
    assert check_fixtures(root).status == "drift"
    assert _registry().corpus_hash != "0" * 64


def test_a_registry_that_omits_the_scenario_manifest_is_rejected(tmp_path: Path) -> None:
    """The registry must hash manifest.json too; the scenario manifest cannot hash itself."""
    root = _copied_evaluations_root(tmp_path)
    registry_path = root / MANIFESTS_DIRECTORY / REGISTRY_FILENAME
    document = cast("dict[str, object]", json.loads(registry_path.read_bytes()))
    files = cast("dict[str, object]", document["files"])
    files.pop(MANIFEST_FILENAME)
    registry_path.write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    outcome = check_corpus_manifests(root)

    assert outcome.problems
    assert any("manifest.json" in problem for problem in outcome.problems)


def test_verifying_the_seed_writes_nothing() -> None:
    """Loading the corpus and both checks leave every scenario and registry byte untouched."""
    scenario_before = _file_state(SCENARIO_DIRECTORY)
    registry_before = _file_state(REGISTRY_PATH.parent)

    scenario = load_scenario(SCENARIO_ID)
    assert scenario.corpus is not None
    check_fixtures()
    check_corpus_manifests()

    assert _file_state(SCENARIO_DIRECTORY) == scenario_before
    assert _file_state(REGISTRY_PATH.parent) == registry_before


def test_committed_corpus_schema_and_registry_model_agree() -> None:
    """The committed corpus schema and the loader's registry model describe one closed shape."""
    schema_path = EVALUATIONS_ROOT / MANIFESTS_DIRECTORY / CORPUS_SCHEMA_FILENAME
    document = cast("dict[str, object]", json.loads(schema_path.read_bytes()))

    assert document["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert document["type"] == "object"
    assert document["additionalProperties"] is False
    assert set(cast("list[str]", document["required"])) == set(CorpusManifest.model_fields)
    properties = cast("dict[str, object]", document["properties"])
    assert set(properties) == set(CorpusManifest.model_fields)
    assert cast("dict[str, object]", properties["synthetic"])["const"] is True
    assert cast("dict[str, object]", properties["format"])["const"] == (
        "roleward.objective-corpus-manifest"
    )

    defs = cast("dict[str, object]", document["$defs"])
    file_schema = cast("dict[str, object]", defs["file"])
    assert set(cast("list[str]", file_schema["required"])) == set(
        fixtures.ManifestFile.model_fields
    )
    file_properties = cast("dict[str, object]", file_schema["properties"])
    assert cast("dict[str, object]", file_properties["sha256"])["pattern"] == SHA256_PATTERN

    actual_schema = cast("dict[str, object]", defs["actual"])
    assert set(cast("list[str]", actual_schema["required"])) == set(
        fixtures.CorpusActualCounts.model_fields
    )
    cases_schema = cast("dict[str, object]", defs["caseCounts"])
    assert set(cast("list[str]", cases_schema["required"])) == set(
        fixtures.CorpusCaseCounts.model_fields
    )
    target_schema = cast("dict[str, object]", defs["lkresTarget"])
    assert set(cast("list[str]", target_schema["required"])) == set(
        fixtures.LkresCorpusTarget.model_fields
    )


def test_registry_discovery_ignores_schemas_and_other_registries() -> None:
    """Discovery finds the one seed registry and never reads a schema or a split as data."""
    paths = corpus_manifest_paths()
    assert [path.name for path in paths] == [REGISTRY_FILENAME]
    assert CORPUS_SCHEMA_FILENAME not in {path.name for path in paths}
    assert "splits.v1.json" not in {path.name for path in paths}
