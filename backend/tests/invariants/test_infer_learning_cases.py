"""INF-E01: the frozen learning-generation cases and their scripted stage map.

Each test pins one clause of the card:

* **Closed and synthetic.** The registry declares its document name, schema version and synthetic
  marker, names every case key explicitly and refuses an unknown field, a non-synthetic document
  or an orphan expectation rather than ignoring it.
* **Frozen inputs.** Every case resolves inside the reviewed `i2-i4` corpus: the objective, the
  source snapshots, the pack version and the expectations file exist, and the expected versions
  agree with the manifest pins in both directions.
* **Four stages, two pack outcomes.** Catalog research, source pack, lesson and curriculum each
  appear, and the pack stage carries both a reused ready pack and a limited pack. The outcome
  vocabulary supports `blocked`; the frozen corpus holds no blocked pack, so no case claims one.
* **Lesson pins.** The lesson case names one activity, objective version, pack version, rubric
  version and a claim with two acceptable passages, and both passages resolve to exact stored
  spans of snapshots the pinned pack selected.
* **Curriculum pins.** The curriculum case names approved objectives, directed prerequisite edges,
  their transitive closure, four weeks of capacity, the uncovered objective with its reason and the
  eight section names in the frozen IDD 7.1 order.
* **Scripted replay.** The fixture adapter replays every pinned outcome, stamps one fixed timestamp
  and refuses an unknown stage or case with a typed error.
* **No clock, provider or network.** The adapter module imports nothing but the standard library
  parsers it needs, `run_scripted_stage` takes no clock or gateway parameter, and running every case
  raises no file, socket or process audit event.
* **No private text.** No outcome carries a URL, address, absolute path, credential, provider
  payload or any window of a frozen source passage.

Everything here is synthetic and offline: the reviewed `i2-i4` corpus, its citation manifest and the
inference registry only. No test writes a fixture, reads an annotation, opens a socket or calls a
model.
"""

from __future__ import annotations

import ast
import inspect
import json
import re
import shutil
import sys
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, cast

import pytest

from roleward.dev.fixtures import DEFAULT_EVALUATIONS_ROOT
from roleward.engine.contracts.planning import PlanAppendix, PlanSection

if TYPE_CHECKING:
    # Pyright resolves a first-party module from the repository root, while pytest puts `backend/`
    # on its import path and loads the same file as `tests.invariants...`. The runtime branch below
    # is the one pytest uses; this branch only gives the checker the fixture module's types.
    from backend.tests.invariants.inference_learning_fixtures import (
        CASE_ID_PATTERN,
        EXPECTATIONS_FILENAME,
        FIXTURE_TIMESTAMP,
        MANIFEST_DOCUMENT,
        MANIFEST_FILENAME,
        SECTION_COUNT,
        STAGE_CASE_KEYS,
        STAGE_FACT_KEYS,
        STAGE_OUTCOMES,
        CaseExpectation,
        LearningCase,
        LearningFixtureError,
        LearningStage,
        PrerequisiteEdge,
        StageOutcomeKind,
        UnknownCaseError,
        UnknownStageError,
        assert_no_private_text,
        load_learning_cases,
        run_scripted_stage,
    )
else:
    from tests.invariants.inference_learning_fixtures import (
        CASE_ID_PATTERN,
        EXPECTATIONS_FILENAME,
        FIXTURE_TIMESTAMP,
        MANIFEST_DOCUMENT,
        MANIFEST_FILENAME,
        SECTION_COUNT,
        STAGE_CASE_KEYS,
        STAGE_FACT_KEYS,
        STAGE_OUTCOMES,
        CaseExpectation,
        LearningCase,
        LearningFixtureError,
        LearningStage,
        PrerequisiteEdge,
        StageOutcomeKind,
        UnknownCaseError,
        UnknownStageError,
        assert_no_private_text,
        load_learning_cases,
        run_scripted_stage,
    )

#: The reviewed evaluations root, resolved by the same reader every fixture consumer uses.
EVALUATIONS_ROOT: Final[Path] = DEFAULT_EVALUATIONS_ROOT

#: The inference fixture directory and the two documents this card adds.
INFERENCE_ROOT: Final[Path] = EVALUATIONS_ROOT / "inference"
MANIFEST_PATH: Final[Path] = INFERENCE_ROOT / MANIFEST_FILENAME
EXPECTATIONS_PATH: Final[Path] = INFERENCE_ROOT / EXPECTATIONS_FILENAME

#: The frozen scenario every learning case reads.
SCENARIO_ID: Final[str] = "i2-i4"
SCENARIO_ROOT: Final[Path] = EVALUATIONS_ROOT / "scenarios" / SCENARIO_ID
CORPUS_PATH: Final[Path] = SCENARIO_ROOT / "corpus.json"
CITATIONS_PATH: Final[Path] = SCENARIO_ROOT / "citations.json"

#: The case identifiers the card fixes, used to select the cases a test speaks about.
RESEARCH_CASE: Final[str] = "learning-research-001"
REUSED_PACK_CASE: Final[str] = "learning-pack-reused-001"
LIMITED_PACK_CASE: Final[str] = "learning-pack-limited-001"
LESSON_CASE: Final[str] = "learning-lesson-001"
CURRICULUM_CASE: Final[str] = "learning-curriculum-001"

#: Every case identifier the registry must hold, in stored order.
CASE_IDS: Final[tuple[str, ...]] = (
    RESEARCH_CASE,
    REUSED_PACK_CASE,
    LIMITED_PACK_CASE,
    LESSON_CASE,
    CURRICULUM_CASE,
)

#: The closed document envelope both fixture files declare.
DOCUMENT_KEYS: Final[frozenset[str]] = frozenset(
    {"document", "schema_version", "synthetic", "created_at", "notes", "cases"}
)

#: Audit event prefixes that would mean a scripted replay touched a file, a socket or a process.
EFFECT_EVENT_PREFIXES: Final[tuple[str, ...]] = ("open", "socket.", "subprocess.", "os.system")

#: Modules the fixture adapter may import; anything else would couple a fixture to a provider.
ALLOWED_ADAPTER_IMPORTS: Final[frozenset[str]] = frozenset(
    {
        "__future__",
        "collections.abc",
        "dataclasses",
        "enum",
        "json",
        "pathlib",
        "re",
        "types",
        "typing",
    }
)

#: Fact names that would mean a provider payload leaked into an outcome.
PROVIDER_PAYLOAD_KEYS: Final[frozenset[str]] = frozenset(
    {"choices", "messages", "model", "prompt", "reasoning", "response", "usage"}
)

#: Length of the source-text window a leaked excerpt would expose; short enough to catch a copy.
EXCERPT_WINDOW: Final[int] = 40

#: An RFC 3339 timestamp with a mandatory timezone, as both documents must declare.
TIMESTAMP_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)


@lru_cache(maxsize=1)
def _corpus() -> Mapping[str, object]:
    """Load the frozen objective corpus once.

    Returns:
        The parsed `i2-i4` corpus document.
    """
    return _object(_read_json(CORPUS_PATH), "corpus")


@lru_cache(maxsize=1)
def _citations() -> Mapping[str, object]:
    """Load the frozen citation manifest once.

    Returns:
        The parsed `i2-i4` citation document with passages and snapshots.
    """
    return _object(_read_json(CITATIONS_PATH), "citations")


@lru_cache(maxsize=1)
def _manifest() -> Mapping[str, object]:
    """Load the learning manifest once, without the adapter's validation.

    Returns:
        The parsed registry document, so a test can inspect raw keys.
    """
    return _object(_read_json(MANIFEST_PATH), "learning manifest")


@lru_cache(maxsize=1)
def _expectations() -> Mapping[str, Mapping[str, object]]:
    """Load the learning expectations once and index them by case identifier.

    Returns:
        One raw expectations entry per case identifier.
    """
    document = _object(_read_json(EXPECTATIONS_PATH), "learning expectations")
    entries: dict[str, Mapping[str, object]] = {}
    for position, entry in enumerate(_array(document["cases"], "learning expectations.cases")):
        where = f"learning expectations.cases[{position}]"
        validated = _object(entry, where)
        entries[_text(validated["case_id"], f"{where}.case_id")] = validated
    return MappingProxyType(entries)


@lru_cache(maxsize=1)
def _pack_entries() -> Mapping[str, tuple[Mapping[str, object], Mapping[str, object]]]:
    """Index the corpus packs by identifier.

    Returns:
        Each pack's own object paired with the objective it targets.
    """
    entries: dict[str, tuple[Mapping[str, object], Mapping[str, object]]] = {}
    for position, entry in enumerate(_array(_corpus()["packs"], "corpus.packs")):
        where = f"corpus.packs[{position}]"
        document = _object(entry, where)
        pack = _object(document["pack"], f"{where}.pack")
        objective = _object(document["objective"], f"{where}.objective")
        entries[_text(pack["id"], f"{where}.pack.id")] = (pack, objective)
    return MappingProxyType(entries)


@lru_cache(maxsize=1)
def _snapshots() -> Mapping[str, Mapping[str, object]]:
    """Index the frozen source snapshots by identifier.

    Returns:
        One snapshot record per identifier.
    """
    snapshots: dict[str, Mapping[str, object]] = {}
    for position, entry in enumerate(_array(_citations()["snapshots"], "citations.snapshots")):
        where = f"citations.snapshots[{position}]"
        snapshot = _object(entry, where)
        snapshots[_text(snapshot["id"], f"{where}.id")] = snapshot
    return MappingProxyType(snapshots)


@lru_cache(maxsize=1)
def _passages() -> Mapping[str, Mapping[str, object]]:
    """Index the frozen exact passages by span identifier.

    Returns:
        One passage record per identifier, with its exact offsets and stored excerpt.
    """
    document = _object(_citations()["passages"], "citations.passages")
    return MappingProxyType(
        {
            span_id: _object(entry, f"citations.passages.{span_id}")
            for span_id, entry in document.items()
        }
    )


def _cases() -> tuple[LearningCase, ...]:
    """Load the learning cases through the adapter under test.

    Returns:
        Every registry case, validated.
    """
    return load_learning_cases(EVALUATIONS_ROOT)


def _case(cases: Sequence[LearningCase], case_id: str) -> LearningCase:
    """Select one loaded case by identifier.

    Args:
        cases: Loaded cases.
        case_id: Identifier to select.

    Returns:
        The matching case.

    Raises:
        AssertionError: If the registry carries no case with that identifier.
    """
    for case in cases:
        if case.case_id == case_id:
            return case
    raise AssertionError(f"the learning registry carries no case {case_id!r}")


def _expectation_of(case: LearningCase) -> CaseExpectation:
    """Return a case's pinned expectation, failing when the loader left it unset.

    Args:
        case: Loaded case.

    Returns:
        The pinned expectation.

    Raises:
        AssertionError: If the case carries none, which would make every assertion vacuous.
    """
    expectation = case.expectation
    assert expectation is not None, f"case {case.case_id!r} loaded without its expectation"
    return expectation


def _mutated_root(tmp_path: Path, mutate: Callable[[dict[str, object]], None]) -> Path:
    """Copy the inference fixtures, mutate the manifest and return a throwaway root.

    Args:
        tmp_path: This test's private directory.
        mutate: Callback that edits the parsed manifest in place.

    Returns:
        A root that holds the mutated `inference/` directory.
    """
    root = tmp_path / "evaluations"
    shutil.copytree(INFERENCE_ROOT, root / "inference")
    path = root / "inference" / MANIFEST_FILENAME
    parsed = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict), "a learning manifest is a JSON object"
    document = cast("dict[str, object]", parsed)
    mutate(document)
    path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return root


def _add_unknown_case_field(document: dict[str, object]) -> None:
    """Add an undeclared key to the first case, which the closed registry must refuse.

    Args:
        document: Parsed manifest, edited in place.
    """
    first = _array(document["cases"], "cases")[0]
    _live_object(first, "case")["unexpected"] = True


def _mark_not_synthetic(document: dict[str, object]) -> None:
    """Mark the manifest as non-synthetic, which the registry must refuse.

    Args:
        document: Parsed manifest, edited in place.
    """
    document["synthetic"] = False


def _bump_schema_version(document: dict[str, object]) -> None:
    """Claim a future schema version, which this adapter must refuse.

    Args:
        document: Parsed manifest, edited in place.
    """
    document["schema_version"] = 2


def _prerequisite_closure(
    edges: Sequence[PrerequisiteEdge], approved: Sequence[str]
) -> dict[str, tuple[str, ...]]:
    """Compute each approved objective's transitive prerequisite order from directed edges.

    Args:
        edges: Directed prerequisite edges, before-objective first.
        approved: Approved objective identifiers, in stored order.

    Returns:
        The closure of each approved objective, in prerequisite-first order.

    Raises:
        AssertionError: If the edges hold a cycle, which no schedule could satisfy.
    """
    direct: dict[str, set[str]] = {objective_id: set() for objective_id in approved}
    for edge in edges:
        assert edge.after_objective_id in direct, (
            f"prerequisite edge targets {edge.after_objective_id!r}, "
            "which the case does not approve"
        )
        assert edge.before_objective_id in direct, (
            f"prerequisite edge needs {edge.before_objective_id!r}, which the case does not approve"
        )
        direct[edge.after_objective_id].add(edge.before_objective_id)

    closure: dict[str, tuple[str, ...]] = {}
    visiting: set[str] = set()

    def render(objective_id: str) -> tuple[str, ...]:
        """Return one objective's prerequisite closure, prerequisites first."""
        if objective_id in closure:
            return closure[objective_id]
        assert objective_id not in visiting, (
            f"prerequisite edges hold a cycle through {objective_id!r}"
        )
        visiting.add(objective_id)
        ordered: list[str] = []
        for prerequisite in sorted(direct[objective_id]):
            for ancestor in render(prerequisite):
                if ancestor not in ordered:
                    ordered.append(ancestor)
            if prerequisite not in ordered:
                ordered.append(prerequisite)
        visiting.discard(objective_id)
        closure[objective_id] = tuple(ordered)
        return closure[objective_id]

    for objective_id in approved:
        render(objective_id)
    return closure


@contextmanager
def _effect_recorder() -> Generator[list[str]]:
    """Record file, socket and process audit events while the block runs.

    Yields:
        The list the hook appends to. `sys.addaudithook` cannot be removed once installed, so the
        hook stays for the session and records nothing outside this block.
    """
    events: list[str] = []
    active = {"recording": True}

    def observe(event: str, args: tuple[object, ...]) -> None:
        """Record one audit event whose name has a watched prefix.

        Args:
            event: Audit event name.
            args: Event arguments, ignored: the name is the whole signal for these prefixes.
        """
        del args
        if active["recording"] and any(
            event.startswith(prefix) for prefix in EFFECT_EVENT_PREFIXES
        ):
            events.append(event)

    sys.addaudithook(observe)
    try:
        yield events
    finally:
        active["recording"] = False


def test_the_learning_manifest_is_closed_synthetic_and_versioned(tmp_path: Path) -> None:
    """The registry declares its closed envelope and refuses a drifted copy."""
    manifest = _manifest()
    expectations = _object(_read_json(EXPECTATIONS_PATH), "learning expectations")
    for document, name in (
        (manifest, MANIFEST_DOCUMENT),
        (expectations, "roleward.inference-learning-expectations"),
    ):
        assert set(document) == DOCUMENT_KEYS
        assert document["document"] == name
        assert document["schema_version"] == 1
        assert document["synthetic"] is True
        assert TIMESTAMP_PATTERN.fullmatch(_text(document["created_at"], "created_at"))
        assert _text(document["notes"], "notes")
    entries = _array(manifest["cases"], "learning manifest.cases")
    assert [_text(_object(entry, "case")["case_id"], "case_id") for entry in entries] == list(
        CASE_IDS
    )
    for entry in entries:
        case = _object(entry, "case")
        stage = LearningStage(_text(case["stage"], "case.stage"))
        assert set(case) == STAGE_CASE_KEYS[stage]
        assert CASE_ID_PATTERN.fullmatch(_text(case["case_id"], "case.case_id"))
        assert case["version"] == 1
        assert case["expectations"] == EXPECTATIONS_FILENAME
        assert case["scenario"] == SCENARIO_ID
    expectations_entries = _array(expectations["cases"], "learning expectations.cases")
    assert len(expectations_entries) == len(entries)

    for index, mutate in enumerate(
        (_add_unknown_case_field, _mark_not_synthetic, _bump_schema_version)
    ):
        root = _mutated_root(tmp_path / f"mutation-{index}", mutate)
        with pytest.raises(LearningFixtureError):
            load_learning_cases(root)


def test_every_case_resolves_frozen_inputs_and_expected_versions() -> None:
    """Every pinned identifier, version and file exists in the frozen corpus."""
    cases = _cases()
    snapshots = _snapshots()
    packs = _pack_entries()
    for case in cases:
        scenario_root = EVALUATIONS_ROOT / "scenarios" / case.scenario
        assert (scenario_root / "manifest.json").is_file()
        assert (scenario_root / "corpus.json").is_file()
        assert (scenario_root / "citations.json").is_file()
        assert (INFERENCE_ROOT / case.expectations).is_file()
        assert case.source_versions, "a learning case pins at least one source snapshot"
        for source in case.source_versions:
            snapshot = snapshots[source.source_id]
            assert snapshot["version"] == source.version
            assert snapshot["reuse_policy"] == "permitted"
        expectation = _expectation_of(case)
        assert expectation.case_id == case.case_id
        assert expectation.version == case.version
        assert expectation.stage is case.stage
        assert set(expectation.facts) == STAGE_FACT_KEYS[case.stage]
        if case.objective_id is not None:
            _pack, objective = _pack_for_objective(case.objective_id)
            assert objective["version"] == case.objective_version
            assert expectation.facts["objective_id"] == case.objective_id
            assert expectation.facts["objective_version"] == case.objective_version
        if case.pack is not None:
            pack, _objective = packs[case.pack.pack_id]
            assert pack["version"] == case.pack.version
            assert expectation.facts["pack_id"] == case.pack.pack_id
            assert expectation.facts["pack_version"] == case.pack.version
            assert expectation.facts["pack_status"] == pack["status"]
            pack_activity = _text(pack["activity_id"], "pack.activity_id")
            assert expectation.facts["activity_id"] == pack_activity
            if case.activity_id is not None:
                assert case.activity_id == pack_activity
            selected = _texts(pack["selected_snapshot_ids"], "selected_snapshot_ids")
            assert [source.source_id for source in case.source_versions] == list(selected)
        elif "selected_snapshot_ids" in expectation.facts:
            assert _texts(
                expectation.facts["selected_snapshot_ids"], "selected_snapshot_ids"
            ) == tuple(source.source_id for source in case.source_versions)

    curriculum = _case(cases, CURRICULUM_CASE)
    union = [
        source_id
        for objective_id in curriculum.approved_objective_ids
        for source_id in _sources_for_objective(objective_id)
    ]
    assert [source.source_id for source in curriculum.source_versions] == union
    assert len(union) == len(set(union))


def test_all_four_stages_and_both_pack_outcomes_are_present() -> None:
    """Every stage appears at least once and the pack stage carries both stored-pack outcomes."""
    cases = _cases()
    assert {case.stage for case in cases} == set(LearningStage)
    outcomes = {_expectation_of(case).outcome for case in cases}
    assert outcomes <= set(StageOutcomeKind)
    assert {StageOutcomeKind.REUSED, StageOutcomeKind.LIMITED} <= {
        _expectation_of(case).outcome for case in cases if case.stage is LearningStage.SOURCE_PACK
    }
    for case in cases:
        expectation = _expectation_of(case)
        assert expectation.outcome in STAGE_OUTCOMES[case.stage]
        # A ready outcome claims every facet is covered, and a limited pack names the facet it
        # could not cover and the acceptance it therefore requires.
        if expectation.outcome is StageOutcomeKind.READY:
            assert not expectation.facts["missing_facets"]
            assert not expectation.facts["conflicting_facets"]
        if case.stage is LearningStage.SOURCE_PACK:
            status = expectation.facts["pack_status"]
            if expectation.outcome is StageOutcomeKind.REUSED:
                assert status == "ready"
                assert expectation.facts["queries_spent"] == 0
            if expectation.outcome is StageOutcomeKind.LIMITED:
                assert status == "limited"
                assert expectation.facts["missing_facets"]
                assert expectation.facts["limited_acceptance_required"] is True
    for stage in LearningStage:
        assert any(case.stage is stage for case in cases), f"no case exercises {stage.value}"
    pack_cases = [case for case in cases if case.stage is LearningStage.SOURCE_PACK]
    assert len(pack_cases) >= 2, "the card requires a ready/reused pack and a limited pack"
    # The vocabulary supports a blocked stage outcome, but the frozen corpus holds no blocked pack,
    # so no case claims one rather than pinning an outcome the corpus cannot express.
    assert StageOutcomeKind.BLOCKED in set(StageOutcomeKind)
    assert StageOutcomeKind.BLOCKED not in outcomes


def test_the_lesson_case_pins_its_pack_rubric_and_citation_alternatives() -> None:
    """The lesson pins one activity, pack, rubric and two exact supporting passages."""
    cases = _cases()
    case = _case(cases, LESSON_CASE)
    expectation = _expectation_of(case)
    assert case.stage is LearningStage.LESSON
    assert case.pack is not None
    assert case.rubric is not None
    assert case.activity_id == "activity:0192c0de-3000-7000-8000-000000000bb9"
    pack, objective = _pack_entries()[case.pack.pack_id]
    selected = _texts(pack["selected_snapshot_ids"], "selected_snapshot_ids")
    assert pack["version"] == case.pack.version
    assert pack["activity_id"] == case.activity_id
    assert pack["objective_id"] == case.objective_id
    assert pack["status"] == "ready"
    assert objective["version"] == case.objective_version
    assert [source.source_id for source in case.source_versions] == list(selected)
    facts = expectation.facts
    assert facts["pack_status"] == pack["status"]
    assert facts["rubric_id"] == case.rubric.rubric_id
    assert facts["rubric_version"] == case.rubric.version
    assert facts["lesson_version"] == 1
    assert facts["limited_acceptance_required"] is False
    assert facts["pack_id"] == case.pack.pack_id
    assert facts["pack_version"] == case.pack.version

    assert len(case.citation_alternatives) == 1
    claim = case.citation_alternatives[0]
    assert len(claim.span_ids) >= 2
    alternatives = cast("Sequence[Mapping[str, object]]", facts["citation_alternatives"])
    assert len(alternatives) == 1
    pinned = _object(alternatives[0], "citation alternative")
    assert pinned["claim"] == claim.claim
    spans = cast("Sequence[Mapping[str, object]]", pinned["alternatives"])
    assert [span["span_id"] for span in spans] == list(claim.span_ids)
    for span in spans:
        passage = _passages()[_text(span["span_id"], "span_id")]
        assert passage["snapshot_id"] == span["snapshot_id"]
        assert passage["start"] == span["start"]
        assert passage["end"] == span["end"]
        assert passage["locator"] == span["locator"]
        assert span["snapshot_id"] in selected
        assert _text(passage["excerpt"], "excerpt")


def test_the_curriculum_case_pins_prerequisites_capacity_and_eight_sections() -> None:
    """The curriculum pins approved objectives, prerequisites, capacity and the eight sections."""
    cases = _cases()
    case = _case(cases, CURRICULUM_CASE)
    expectation = _expectation_of(case)
    assert case.stage is LearningStage.CURRICULUM
    approved = case.approved_objective_ids
    assert len(approved) == len(set(approved)) >= 2
    assert case.section_names == tuple(section.value for section in PlanSection)
    assert len(case.section_names) == SECTION_COUNT == len(PlanSection)
    assert case.appendix_names == tuple(appendix.value for appendix in PlanAppendix)
    assert tuple(section.value for section in PlanSection)[0] == "preparation_strategy"
    assert tuple(section.value for section in PlanSection)[7] == "personalised_priorities"

    facts = expectation.facts
    assert _texts(facts["approved_objective_ids"], "approved_objective_ids") == approved
    assert set(_object(facts["objective_versions"], "objective_versions")) == set(approved)
    for objective_id, version in _object(facts["objective_versions"], "objective_versions").items():
        _pack, objective = _pack_for_objective(objective_id)
        assert objective["version"] == version

    edges = case.prerequisite_edges
    assert edges, "the curriculum pin must state at least one prerequisite dependency"
    for edge in edges:
        assert edge.before_objective_id != edge.after_objective_id
    recorded = [
        {
            "before_objective_id": _text(edge["before_objective_id"], "before"),
            "after_objective_id": _text(edge["after_objective_id"], "after"),
        }
        for edge in cast("Sequence[Mapping[str, object]]", facts["prerequisite_edges"])
    ]
    assert recorded == [
        {
            "before_objective_id": edge.before_objective_id,
            "after_objective_id": edge.after_objective_id,
        }
        for edge in edges
    ]
    closure = _prerequisite_closure(edges, approved)
    assert _object(facts["prerequisite_closure"], "prerequisite_closure") == {
        objective_id: list(required) for objective_id, required in closure.items()
    }

    capacity = case.weekly_capacity_minutes
    assert capacity == _numbers(facts["weekly_capacity_minutes"], "weekly_capacity_minutes")
    assert capacity and all(minutes > 0 for minutes in capacity)
    assert sum(capacity) == facts["total_capacity_minutes"]

    uncovered = cast("Sequence[Mapping[str, object]]", facts["uncovered_objectives"])
    assert {entry["objective_id"] for entry in uncovered} == set(case.uncovered_objective_ids)
    assert set(case.uncovered_objective_ids) <= set(approved)
    for entry in uncovered:
        reason = _text(entry["reason"], "uncovered reason")
        assert reason in expectation.limitations


def test_the_scripted_adapter_returns_the_pinned_outcome_for_every_case() -> None:
    """Every case replays exactly the facts and versions its expectation pins."""
    cases = _cases()
    pinned = _expectations()
    assert set(pinned) == {case.case_id for case in cases}
    for case in cases:
        expectation = _expectation_of(case)
        outcome = run_scripted_stage(case)
        raw = _object(pinned[case.case_id], f"expectation {case.case_id}")
        assert outcome.case_id == case.case_id
        assert outcome.version == case.version
        assert outcome.stage is case.stage
        assert outcome.outcome is expectation.outcome
        assert dict(outcome.facts) == dict(expectation.facts)
        assert raw["outcome"] == outcome.outcome.value
        assert raw["facts"] == dict(outcome.facts)
        assert outcome.limitations == expectation.limitations
        assert outcome.unmeasured == expectation.unmeasured
        assert outcome.recorded_at == FIXTURE_TIMESTAMP
        assert outcome.trace == (
            f"learning-case:{case.case_id}",
            f"learning-outcome:{case.case_id}.v{case.version}",
            f"learning-stage:{case.stage.value}",
        )
        assert run_scripted_stage(case) == outcome, "a scripted replay must be deterministic"

    first = cases[0]
    with pytest.raises(UnknownStageError):
        run_scripted_stage(replace(first, stage=cast("LearningStage", "quantum")))
    with pytest.raises(UnknownCaseError):
        run_scripted_stage(replace(first, expectation=None))
    foreign = CaseExpectation(
        case_id="learning-other-001",
        version=1,
        stage=first.stage,
        outcome=StageOutcomeKind.READY,
        facts=MappingProxyType({}),
    )
    with pytest.raises(UnknownCaseError):
        run_scripted_stage(replace(first, expectation=foreign))


def test_the_scripted_adapter_never_reads_a_clock_provider_or_network() -> None:
    """The adapter imports no provider, takes no clock and raises no file or socket event."""
    cases = _cases()
    module = sys.modules[run_scripted_stage.__module__]
    source = inspect.getsource(module)
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)
    assert imported <= ALLOWED_ADAPTER_IMPORTS, (
        f"the fixture adapter imports modules outside its allowlist: "
        f"{', '.join(sorted(imported - ALLOWED_ADAPTER_IMPORTS))}"
    )
    assert list(inspect.signature(run_scripted_stage).parameters) == ["case"], (
        "a clock, gateway or store parameter would let a replay read live state"
    )

    with _effect_recorder() as events:
        replayed = tuple(run_scripted_stage(case) for case in cases)
    assert events == [], f"a scripted replay raised audit events: {', '.join(events)}"
    assert tuple(outcome.recorded_at for outcome in replayed) == (FIXTURE_TIMESTAMP,) * len(cases)
    assert tuple(run_scripted_stage(case) for case in cases) == replayed


def test_no_outcome_carries_source_text_private_data_or_a_provider_payload() -> None:
    """No outcome field, note or fact leaks a passage, an address, a secret or a model payload."""
    cases = _cases()
    excerpts = [_text(passage["excerpt"], "excerpt") for passage in _passages().values()]
    assert len(excerpts) == len(_passages()) >= 27
    for case in cases:
        outcome = run_scripted_stage(case)
        text = assert_no_private_text(outcome)
        assert set(outcome.facts) & PROVIDER_PAYLOAD_KEYS == set()
        for excerpt in excerpts:
            assert excerpt not in text
            for start in range(0, max(len(excerpt) - EXCERPT_WINDOW + 1, 1)):
                assert excerpt[start : start + EXCERPT_WINDOW] not in text, (
                    f"outcome {outcome.case_id!r} copies source text at offset {start}"
                )

    leaked = replace(
        run_scripted_stage(cases[0]),
        limitations=("see https://example.invalid/private for the passage",),
    )
    with pytest.raises(LearningFixtureError):
        assert_no_private_text(leaked)
    private = replace(
        run_scripted_stage(cases[0]),
        facts=MappingProxyType({**dict(run_scripted_stage(cases[0]).facts), "prompt": "fenced"}),
    )
    with pytest.raises(LearningFixtureError):
        assert_no_private_text(private)


def _read_json(path: Path) -> object:
    """Read one UTF-8 JSON document.

    Args:
        path: File to read.

    Returns:
        The parsed value.
    """
    return json.loads(path.read_text(encoding="utf-8"))


def _object(value: object, where: str) -> dict[str, object]:
    """Require a JSON object with string keys.

    Args:
        value: Raw value.
        where: Location string used in assertion messages.

    Returns:
        The value as a string-keyed dictionary.

    Raises:
        AssertionError: If the value is not an object.
    """
    assert isinstance(value, dict), f"{where} must be a JSON object"
    document: dict[str, object] = {}
    for key, item in cast("Mapping[object, object]", value).items():
        assert isinstance(key, str), f"{where} must use string keys"
        document[key] = item
    return document


def _array(value: object, where: str) -> list[object]:
    """Require a JSON array.

    Args:
        value: Raw value.
        where: Location string used in assertion messages.

    Returns:
        The value as a list.

    Raises:
        AssertionError: If the value is not an array.
    """
    assert isinstance(value, list), f"{where} must be a JSON array"
    return list(cast("Sequence[object]", value))


def _live_object(value: object, where: str) -> dict[str, object]:
    """Require a JSON object without copying it, so a mutation reaches the parsed document.

    Args:
        value: Raw value taken from a parsed document.
        where: Location string used in assertion messages.

    Returns:
        The same object, typed.

    Raises:
        AssertionError: If the value is not an object.
    """
    assert isinstance(value, dict), f"{where} must be a JSON object"
    return cast("dict[str, object]", value)


def _text(value: object, where: str) -> str:
    """Require a non-empty string.

    Args:
        value: Raw value.
        where: Location string used in assertion messages.

    Returns:
        The string.

    Raises:
        AssertionError: If the value is not a non-empty string.
    """
    assert isinstance(value, str) and value, f"{where} must be a non-empty string"
    return value


def _texts(value: object, where: str) -> tuple[str, ...]:
    """Require an array of strings.

    Args:
        value: Raw value.
        where: Location string used in assertion messages.

    Returns:
        The strings in stored order.
    """
    return tuple(
        _text(item, f"{where}[{index}]") for index, item in enumerate(_array(value, where))
    )


def _numbers(value: object, where: str) -> tuple[int, ...]:
    """Require an array of integers.

    Args:
        value: Raw value.
        where: Location string used in assertion messages.

    Returns:
        The integers in stored order.

    Raises:
        AssertionError: If an entry is not an integer.
    """
    numbers: list[int] = []
    for index, item in enumerate(_array(value, where)):
        assert isinstance(item, int) and not isinstance(item, bool), (
            f"{where}[{index}] must be an integer"
        )
        numbers.append(item)
    return tuple(numbers)


def _pack_for_objective(objective_id: str) -> tuple[Mapping[str, object], Mapping[str, object]]:
    """Return the corpus pack and objective for one objective identifier.

    Args:
        objective_id: Objective the pack targets.

    Returns:
        The pack record and its objective record.

    Raises:
        AssertionError: If the corpus holds no pack for the objective.
    """
    for pack, objective in _pack_entries().values():
        if objective["id"] == objective_id:
            return pack, objective
    raise AssertionError(f"the corpus holds no pack for {objective_id!r}")


def _sources_for_objective(objective_id: str) -> list[str]:
    """Return the selected snapshot identifiers of one objective's frozen pack.

    Args:
        objective_id: Objective whose pack sources are read.

    Returns:
        The selected snapshot identifiers in pack order.
    """
    pack, _objective = _pack_for_objective(objective_id)
    return list(_texts(pack["selected_snapshot_ids"], "selected_snapshot_ids"))
