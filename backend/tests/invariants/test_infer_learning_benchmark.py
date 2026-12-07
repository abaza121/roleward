"""INF-E06: the scripted learning comparison and the receipt that publishes it.

The card asks for one receipt a reviewer can read, so each test pins one clause of it:

* **Every case, every kind.** The five frozen registry cases project into all six observation kinds
  — eight observations — and the composition names exactly the cases the registry holds.
* **Closed facts.** `facts` holds the declared integer and boolean keys only: a registry list fact
  is a count, and no claim, reason, excerpt, locator, URL, credential or learner datum survives the
  projection.
* **Setup errors are refused.** A repeated `(kind, case_id, case_version)`, a stage this receipt
  knows no observation for and a label set that leaves a kind unsubstantiated all raise `ValueError`
  rather than publishing a smaller receipt.
* **Counts and closed labels.** `supported_citations` is the lesson expectation's alternative count
  and `explicit_limits` holds only labels the comparison's own observations substantiate.
* **A closed, sorted, redacted document.** The comparison document has one key set, sorted keys,
  every observation key sorted, and no stored identifier or free-text registry value in it.
* **Scripted and unmeasured, separately.** Every observation, the comparison and the document state
  `scripted: true` and `live_disposition: "unmeasured"`; the two reproduction commands are named and
  the unmeasured statements say that no live latency, token or spend figure exists.
* **One experiment, held.** The receipt names `live_paired_learning_measurement` and records
  `no_live_approval` as the reason it did not run, and it makes no promotion claim.
* **The join is exact.** The evidence document matches the run's rows to the comparison's cases and
  refuses a mismatch rather than claiming evidence a run did not produce.
* **The runner is unchanged.** `benchmark-inference --scenario learning --mode scripted` still emits
  the same five rows, the same document and exit code zero.
* **No transport, no socket.** The composition imports the report alias only — its label model is a
  type-checking reference — and composing it raises no socket audit event.

Everything here is offline: the suite's autouse network guard stays active, the labels come from the
replay gateway over the reviewed expectation documents, and no test constructs a live request, reads
a credential or calls a provider.
"""

from __future__ import annotations

import ast
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Final, cast

import pytest

from roleward.dev import benchmark_inference, inference_learning
from roleward.dev import cli as dev_cli
from roleward.dev.benchmark_inference import (
    DEFAULT_CASES_ROOT,
    GENERATION_LIMITS,
    REPLAY_TASK,
    BenchmarkCase,
    BenchmarkRequest,
    BenchmarkRun,
    LearningReplay,
    Mode,
    ReplayGateway,
    Scenario,
    ScriptedClock,
    Transport,
    Variant,
    learning_evidence_document,
    load_cases,
    run_benchmark,
)
from roleward.dev.inference_learning import (
    EXPLICIT_LIMITS,
    HOLD_REASONS,
    NEXT_EXPERIMENT,
    PROJECTED_FACT_KEYS,
    SCRIPTED_EVIDENCE,
    STAGE_OBSERVATIONS,
    UNMEASURED_STATEMENTS,
    LearningComparison,
    LearningObservation,
    ObservationKind,
    compose_learning_comparison,
    learning_comparison_document,
)

#: The composition module this card adds, read as source by the import and socket checks.
MODULE_PATH: Final[Path] = Path(inference_learning.__file__)

#: The five frozen registry cases, in registry order.
CASE_IDS: Final[tuple[str, ...]] = (
    "learning-research-001",
    "learning-pack-reused-001",
    "learning-pack-limited-001",
    "learning-lesson-001",
    "learning-curriculum-001",
)

#: The kinds each case substantiates, which is the card's whole projection plan.
EXPECTED_KINDS: Final[Mapping[str, tuple[ObservationKind, ...]]] = {
    "learning-research-001": (ObservationKind.ACQUISITION,),
    "learning-pack-reused-001": (ObservationKind.PACK,),
    "learning-pack-limited-001": (ObservationKind.PACK,),
    "learning-lesson-001": (ObservationKind.LESSON, ObservationKind.VALIDATION),
    "learning-curriculum-001": (
        ObservationKind.DRAFT,
        ObservationKind.SCHEDULING,
        ObservationKind.VALIDATION,
    ),
}

#: The limit labels this receipt reports: a limited pack, a facet no passage covers, one uncovered
#: objective.
RECEIPT_LIMITS: Final[tuple[str, ...]] = (
    "limited_pack",
    "source_limited",
    "declared_uncovered_objective",
)

#: The citation alternatives the lesson expectation pins, counted rather than quoted.
SUPPORTED_CITATIONS: Final[int] = 2

#: The closed key set of the comparison document; no key outside it may appear.
DOCUMENT_KEYS: Final[frozenset[str]] = frozenset(
    {
        "case_count",
        "case_ids",
        "explicit_limits",
        "hold_reason",
        "live_disposition",
        "observation_count",
        "observations",
        "recommended_next_experiment",
        "scripted",
        "scripted_evidence",
        "supported_citations",
        "unmeasured",
    }
)

#: The closed key set of one rendered observation.
OBSERVATION_KEYS: Final[frozenset[str]] = frozenset(
    {
        "case_id",
        "case_version",
        "facts",
        "kind",
        "limitation_count",
        "live_disposition",
        "outcome",
        "scripted",
        "stage",
    }
)

#: The closed key set of the evidence document.
EVIDENCE_KEYS: Final[frozenset[str]] = frozenset({"case_count", "comparison", "report"})

#: Modules the composition may import: the standard library parsers it needs and the report alias.
ALLOWED_IMPORTS: Final[frozenset[str]] = frozenset(
    {
        "__future__",
        "collections.abc",
        "dataclasses",
        "enum",
        "re",
        "types",
        "typing",
        "roleward.dev.inference_report",
    }
)

#: Module prefixes that would make the composition depend on a transport or a provider.
FORBIDDEN_IMPORT_PREFIXES: Final[tuple[str, ...]] = (
    "http",
    "httpx",
    "requests",
    "roleward.adapters",
    "socket",
    "ssl",
    "subprocess",
    "urllib",
)

#: Text fragments that would mean a URL, a credential or a stored identifier reached a document.
FORBIDDEN_DOCUMENT_FRAGMENTS: Final[tuple[str, ...]] = (
    "://",
    "activity:",
    "bearer",
    "objective:",
    "pack:",
    "password",
    "rubric:",
    "sk-",
    "source:",
    "span:",
    "www.",
)

#: Words that would turn the receipt into a promotion or approval claim.
FORBIDDEN_CLAIM_WORDS: Final[tuple[str, ...]] = (
    "approved_for",
    "mastery",
    "promoted",
    "promotion",
    "signoff",
)

#: The closed fact names each stage and kind must publish, read from the module under test.
CLOSED_FACT_KEYS: Final[Mapping[tuple[str, ObservationKind], tuple[str, ...]]] = PROJECTED_FACT_KEYS


def _cases() -> tuple[BenchmarkCase, ...]:
    """Read the learning registry through the runner's own loader.

    Returns:
        The five frozen cases, each holding the expectation entry it replays.
    """
    return load_cases(DEFAULT_CASES_ROOT, Scenario.LEARNING)


def _gateway(cases: Sequence[BenchmarkCase]) -> ReplayGateway:
    """Build the replay gateway one scripted learning run answers through.

    Args:
        cases: Cases the gateway replays.

    Returns:
        The scripted gateway over those cases.
    """
    return ReplayGateway(cases)


def _labels(cases: Sequence[BenchmarkCase]) -> tuple[LearningReplay, ...]:
    """Read each case's reviewed expectation as the validated label the gateway answers with.

    The labels come through `ReplayGateway.generate`, so they are exactly the documents a scripted
    run replays: validated by the adapter's own JSON and strict-schema path, not by a second copy of
    it in this suite.

    Args:
        cases: Cases whose expectation entries the gateway answers with.

    Returns:
        One validated `LearningReplay` label per case, in registry order.
    """
    gateway = _gateway(cases)
    labels: list[LearningReplay] = []
    for case in cases:
        result = gateway.generate(
            task=REPLAY_TASK,
            context=f"case_id: {case.case_id}\nscenario: learning\nversion: {case.case_version}\n",
            output_schema=LearningReplay,
            limits=GENERATION_LIMITS,
        )
        labels.append(result.output)
    return tuple(labels)


def _request(scenario: Scenario = Scenario.LEARNING) -> BenchmarkRequest:
    """Build one scripted buffered baseline request for a scenario.

    Args:
        scenario: Case family the run executes.

    Returns:
        The request, with no report path, no live ceiling and no approval.
    """
    return BenchmarkRequest(
        scenario=scenario,
        mode=Mode.SCRIPTED,
        variant=Variant.BASELINE,
        transport=Transport.BUFFERED,
        report_path=None,
        max_calls=None,
        max_spend_micros=None,
        live_approved=False,
    )


def _run(scenario: Scenario = Scenario.LEARNING) -> BenchmarkRun:
    """Run one scripted request through the runner over its own case registry.

    Args:
        scenario: Case family the run executes.

    Returns:
        The run, whose rows and canonical document the assertions read.
    """
    return run_benchmark(
        _request(scenario),
        cases_root=DEFAULT_CASES_ROOT,
        clock=ScriptedClock(),
        gateway=_gateway(load_cases(DEFAULT_CASES_ROOT, scenario)),
    )


def _comparison(
    labels: Sequence[LearningReplay] | None = None,
) -> LearningComparison:
    """Compose the receipt's comparison over the given labels or the registry's own.

    Args:
        labels: Labels to compose, or `None` to read them from the registry.

    Returns:
        The composed comparison over the five frozen cases.
    """
    return compose_learning_comparison(
        _labels(_cases()) if labels is None else labels,
        supported_citations=SUPPORTED_CITATIONS,
        explicit_limits=RECEIPT_LIMITS,
    )


def _observation(
    comparison: LearningComparison, kind: ObservationKind, case_id: str
) -> LearningObservation:
    """Select one observation by kind and case, failing when the comparison carries none.

    Args:
        comparison: Comparison to read.
        kind: Observation kind to select.
        case_id: Case to select.

    Returns:
        The single matching observation.

    Raises:
        AssertionError: If the comparison reports no such observation, or reports it twice.
    """
    matches = [
        item for item in comparison.observations if item.kind is kind and item.case_id == case_id
    ]
    assert len(matches) == 1, f"expected one {kind.value} observation of {case_id}"
    return matches[0]


def _rendered(document: Mapping[str, object]) -> str:
    """Serialise one document exactly as a report writer would.

    Args:
        document: Document to serialise.

    Returns:
        The canonical JSON text, sorted by key, which is what a reader compares.
    """
    return json.dumps(document, sort_keys=True)


def _fact_values(entry: Mapping[str, object], key: str) -> list[object]:
    """Return one raw registry list fact as unknown items.

    Args:
        entry: Parsed expectation entry.
        key: Fact name expected to hold a list.

    Returns:
        The stored items in order, or an empty list when the stage carries no such fact.

    Raises:
        AssertionError: If a fact of that name is present and is not a list.
    """
    facts = entry["facts"]
    assert isinstance(facts, dict), "a registry entry stores its facts as an object"
    value = cast("Mapping[str, object]", facts).get(key)
    if value is None:
        return []
    assert isinstance(value, list), f"the registry stores {key} as a list"
    return list(cast("list[object]", value))


def _registry_prose(cases: Sequence[BenchmarkCase]) -> tuple[str, ...]:
    """Collect every free-text registry value the receipt must not copy.

    Args:
        cases: Cases whose expectation entries hold the prose.

    Returns:
        The citation claim texts, the uncovered-objective reasons and every recorded limitation,
        which are the only free-text values of a learning expectation.
    """
    prose: list[str] = []
    for case in cases:
        for claim in _fact_values(case.expectation, "citation_alternatives"):
            assert isinstance(claim, dict), "a citation claim is an object"
            text = cast("Mapping[str, object]", claim)["claim"]
            assert isinstance(text, str)
            prose.append(text)
        for objective in _fact_values(case.expectation, "uncovered_objectives"):
            assert isinstance(objective, dict), "an uncovered objective is an object"
            reason = cast("Mapping[str, object]", objective)["reason"]
            assert isinstance(reason, str)
            prose.append(reason)
        limitations = case.expectation["limitations"]
        assert isinstance(limitations, list)
        prose.extend(item for item in cast("list[object]", limitations) if isinstance(item, str))
    return tuple(prose)


def _runtime_imports(path: Path) -> frozenset[str]:
    """Collect every module one file imports at runtime, ignoring type-checking branches.

    Args:
        path: File to parse; never imported or executed here, only read.

    Returns:
        Absolute module names of the module's runtime `import` and `from ... import` statements.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    collector = _RuntimeImportCollector()
    collector.visit(tree)
    return frozenset(collector.modules)


class _RuntimeImportCollector(ast.NodeVisitor):
    """Collect runtime imports, pruning the bodies of `TYPE_CHECKING` guards.

    Attributes:
        modules: Absolute module names collected so far.
    """

    def __init__(self) -> None:
        """Start a collector that has seen no import."""
        self.modules: set[str] = set()

    def visit_If(self, node: ast.If) -> None:
        """Skip a type-checking branch, whose imports never run, and visit the rest.

        Args:
            node: The `if` statement being visited.
        """
        if _is_type_checking(node.test):
            for statement in node.orelse:
                self.visit(statement)
            return
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        """Record every name of one `import` statement.

        Args:
            node: The `import` statement being visited.
        """
        self.modules.update(alias.name for alias in node.names)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        """Record the module of one `from ... import` statement.

        Args:
            node: The `from ... import` statement being visited.
        """
        if node.module:
            self.modules.add(node.module)


def _referenced_names(path: Path) -> frozenset[str]:
    """Collect every name and attribute one file's code refers to.

    Args:
        path: File to parse; never imported or executed here, only read.

    Returns:
        The bare identifiers of name loads and the attribute names of attribute accesses. Docstring
        prose is a string constant rather than a name, so it is not collected.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    return frozenset(names)


def _is_type_checking(test: ast.expr) -> bool:
    """Report whether one `if` test is the `TYPE_CHECKING` guard.

    Args:
        test: The `if` statement's test expression.

    Returns:
        True for a bare `TYPE_CHECKING` name, the one guard a type-only import sits under.
    """
    return isinstance(test, ast.Name) and test.id == "TYPE_CHECKING"


def test_the_composition_covers_every_case_and_all_six_observation_kinds() -> None:
    """The five frozen cases project into all six kinds, eight observations in total."""
    cases = _cases()
    comparison = _comparison()

    assert tuple(case.case_id for case in cases) == CASE_IDS
    assert len(comparison.case_ids) == len(CASE_IDS) == 5
    assert comparison.case_ids == tuple(sorted(CASE_IDS))
    assert len(ObservationKind) == 6
    assert {observation.kind for observation in comparison.observations} == set(ObservationKind)
    assert len(comparison.observations) == 8

    for case_id, kinds in EXPECTED_KINDS.items():
        reported = tuple(
            observation.kind.value
            for observation in comparison.observations
            if observation.case_id == case_id
        )
        assert reported == tuple(kind.value for kind in kinds)

    stages = {case.case_id: case.expectation["stage"] for case in cases}
    for observation in comparison.observations:
        assert observation.case_id in CASE_IDS
        assert observation.case_version == 1
        assert observation.stage == stages[observation.case_id]
        assert observation.kind in STAGE_OBSERVATIONS[observation.stage]

    keys = [
        (observation.kind.value, observation.case_id, observation.case_version)
        for observation in comparison.observations
    ]
    assert keys == sorted(keys)
    assert len(set(keys)) == len(keys)

    # The scripted run reports one row per registry case, which is what the join below matches.
    run = _run()
    assert {row.case_id for row in run.rows} == set(comparison.case_ids)


def test_the_five_cases_project_to_their_closed_facts_without_reason_prose() -> None:
    """Every observation publishes exactly its closed fact keys, with no free text among them."""
    cases = _cases()
    comparison = _comparison()
    registry_stages = {case.expectation["stage"] for case in cases}

    assert inference_learning.REGISTRY_STAGES == benchmark_inference.LEARNING_STAGES
    assert inference_learning.REGISTRY_OUTCOMES == benchmark_inference.LEARNING_OUTCOMES
    assert set(STAGE_OBSERVATIONS) == inference_learning.REGISTRY_STAGES
    assert registry_stages == inference_learning.REGISTRY_STAGES

    for observation in comparison.observations:
        expected = CLOSED_FACT_KEYS[(observation.stage, observation.kind)]
        assert tuple(observation.facts) == expected
        assert list(observation.facts) == sorted(observation.facts)
        for name, value in observation.facts.items():
            assert not isinstance(value, str), f"fact {name} carries free text"
            assert isinstance(value, (int, bool)), f"fact {name} is not a closed scalar"
            assert value >= 0

    acquisition = _observation(comparison, ObservationKind.ACQUISITION, "learning-research-001")
    assert dict(acquisition.facts) == {
        "conflicting_facet_count": 0,
        "covered_facet_count": 3,
        "missing_facet_count": 0,
        "objective_version": 1,
        "queries_spent": 3,
        "selected_snapshot_count": 3,
    }
    assert acquisition.outcome == "ready"
    assert acquisition.limitation_count == 0

    reused = _observation(comparison, ObservationKind.PACK, "learning-pack-reused-001")
    limited = _observation(comparison, ObservationKind.PACK, "learning-pack-limited-001")
    assert reused.outcome == "reused"
    assert reused.facts["queries_spent"] == 0
    assert reused.facts["limited_acceptance_required"] is False
    assert limited.outcome == "limited"
    assert limited.facts["queries_spent"] == 4
    assert limited.facts["missing_facet_count"] == 1
    assert limited.facts["unresolved_facet_count"] == 1
    assert limited.facts["version_conflict_count"] == 2
    assert limited.facts["limited_acceptance_required"] is True
    # The limited pack's three limitations are counted, and their prose is never copied.
    reported = cases[2].expectation["limitations"]
    assert isinstance(reported, list)
    assert limited.limitation_count == len(cast("list[object]", reported)) == 3

    lesson = _observation(comparison, ObservationKind.LESSON, "learning-lesson-001")
    assert lesson.facts["citation_claim_count"] == 1
    assert lesson.facts["citation_alternative_count"] == SUPPORTED_CITATIONS
    assert lesson.facts["limited_acceptance_required"] is False

    draft = _observation(comparison, ObservationKind.DRAFT, "learning-curriculum-001")
    assert dict(draft.facts) == {
        "approved_objective_count": 4,
        "covered_objective_count": 3,
        "plan_version": 1,
        "prerequisite_closure_entry_count": 4,
        "prerequisite_edge_count": 2,
        "uncovered_objective_count": 1,
    }
    assert draft.limitation_count == 1

    scheduling = _observation(comparison, ObservationKind.SCHEDULING, "learning-curriculum-001")
    assert dict(scheduling.facts) == {
        "dependency_ordered_objective_count": 2,
        "placed_objective_count": 4,
        "total_capacity_minutes": 1440,
        "weekly_capacity_minutes_match_total": True,
        "weekly_capacity_week_count": 4,
    }

    lesson_validation = _observation(comparison, ObservationKind.VALIDATION, "learning-lesson-001")
    assert dict(lesson_validation.facts) == {
        "citation_alternative_count": SUPPORTED_CITATIONS,
        "citation_claim_count": 1,
        "limited_acceptance_required": False,
        "rubric_pinned": True,
        "validated_citation_alternative_count": SUPPORTED_CITATIONS,
    }
    curriculum_validation = _observation(
        comparison, ObservationKind.VALIDATION, "learning-curriculum-001"
    )
    assert dict(curriculum_validation.facts) == {
        "appendix_count": 3,
        "declared_limitation_count": 1,
        "section_count": 8,
        "uncovered_objective_count": 1,
    }

    prose = _registry_prose(cases)
    assert prose, "the registry holds the prose this receipt must not copy"
    rendered = _rendered(learning_comparison_document(comparison))
    for text in prose:
        assert text not in rendered


def test_a_duplicate_observation_or_a_missing_stage_is_refused() -> None:
    """A repeated observation, an unknown stage and an unsubstantiated kind are setup errors."""
    cases = _cases()
    labels = _labels(cases)

    with pytest.raises(ValueError, match="needs at least one labelled case"):
        compose_learning_comparison((), supported_citations=SUPPORTED_CITATIONS)
    with pytest.raises(ValueError, match="repeats acquisition of learning-research-001"):
        compose_learning_comparison(
            (*labels, labels[0]),
            supported_citations=SUPPORTED_CITATIONS,
            explicit_limits=RECEIPT_LIMITS,
        )

    unknowable = LearningReplay.model_validate(
        {**labels[0].model_dump(), "stage": "video_transcript"}
    )
    with pytest.raises(ValueError, match="stage 'video_transcript' has no observation"):
        compose_learning_comparison(
            (*labels, unknowable),
            supported_citations=SUPPORTED_CITATIONS,
        )

    # Dropping the curriculum label leaves the draft and scheduling kinds unsubstantiated.
    without_curriculum = tuple(label for label in labels if label.stage != "curriculum")
    with pytest.raises(ValueError, match="substantiate no observation for draft, scheduling"):
        compose_learning_comparison(
            without_curriculum,
            supported_citations=SUPPORTED_CITATIONS,
            explicit_limits=("limited_pack", "source_limited"),
        )

    # The comparison itself refuses a repeated key even when a caller builds it directly.
    comparison = _comparison(labels)
    duplicated = (*comparison.observations, comparison.observations[0])
    with pytest.raises(ValueError, match="names each \\(kind, case, version\\) once"):
        replace(comparison, observations=duplicated)

    # A label whose facts omit a projected key is refused rather than reported as zero.
    broken = labels[3].model_copy(update={"facts": {"lesson_version": 1}})
    with pytest.raises(ValueError, match="fact citation_alternatives is a list"):
        compose_learning_comparison(
            (*labels[:3], broken, labels[4]),
            supported_citations=SUPPORTED_CITATIONS,
            explicit_limits=RECEIPT_LIMITS,
        )


def test_supported_citations_and_explicit_limits_are_counts_and_closed_labels() -> None:
    """The receipt publishes the lesson's citation count and only substantiated limit labels."""
    cases = _cases()
    labels = _labels(cases)
    comparison = _comparison(labels)

    alternatives = 0
    for claim in _fact_values(cases[3].expectation, "citation_alternatives"):
        assert isinstance(claim, dict), "a citation claim is an object"
        entries = cast("Mapping[str, object]", claim)["alternatives"]
        assert isinstance(entries, list)
        alternatives += len(cast("list[object]", entries))
    assert comparison.supported_citations == alternatives == SUPPORTED_CITATIONS
    assert comparison.explicit_limits == (
        "declared_uncovered_objective",
        "limited_pack",
        "source_limited",
    )
    assert set(comparison.explicit_limits) <= EXPLICIT_LIMITS
    for label in comparison.explicit_limits:
        assert " " not in label, "a limit is a closed label, never a sentence"

    with pytest.raises(ValueError, match="closed labels"):
        compose_learning_comparison(
            labels,
            supported_citations=SUPPORTED_CITATIONS,
            explicit_limits=("the pack was too short",),
        )
    with pytest.raises(ValueError, match="non-negative integer"):
        compose_learning_comparison(labels, supported_citations=-1)
    with pytest.raises(ValueError, match="non-negative integer"):
        compose_learning_comparison(labels, supported_citations=True)

    # Without the limited pack nothing substantiates its two limits, so claiming them is refused.
    ready_only = tuple(label for label in labels if label.case_id != "learning-pack-limited-001")
    with pytest.raises(ValueError, match="do not substantiate limited_pack"):
        compose_learning_comparison(
            ready_only,
            supported_citations=SUPPORTED_CITATIONS,
            explicit_limits=("limited_pack",),
        )
    with pytest.raises(ValueError, match="do not substantiate source_limited"):
        compose_learning_comparison(
            ready_only,
            supported_citations=SUPPORTED_CITATIONS,
            explicit_limits=("source_limited",),
        )


def test_the_comparison_document_is_closed_sorted_and_redacted() -> None:
    """The document has one key set, sorted keys and no stored identifier or registry prose."""
    cases = _cases()
    comparison = _comparison(_labels(cases))
    document = learning_comparison_document(comparison)

    assert set(document) == DOCUMENT_KEYS
    assert list(document) == sorted(document)
    assert _rendered(document) == json.dumps(document, sort_keys=True)
    assert document["case_count"] == 5
    assert document["observation_count"] == 8
    assert document["supported_citations"] == SUPPORTED_CITATIONS

    observations = document["observations"]
    assert isinstance(observations, list)
    rendered_observations = cast("list[object]", observations)
    assert len(rendered_observations) == 8
    for entry in rendered_observations:
        assert isinstance(entry, dict)
        rendered = cast("Mapping[str, object]", entry)
        assert set(rendered) == OBSERVATION_KEYS
        assert list(rendered) == sorted(rendered)
        facts = rendered["facts"]
        assert isinstance(facts, dict)
        closed = cast("Mapping[str, object]", facts)
        assert list(closed) == sorted(closed)
        for value in closed.values():
            assert isinstance(value, (int, bool)) and not isinstance(value, str)

    rendered_text = _rendered(document)
    lowered = rendered_text.lower()
    for fragment in FORBIDDEN_DOCUMENT_FRAGMENTS:
        assert fragment not in lowered, f"the document carries {fragment}"
    for text in _registry_prose(cases):
        assert text not in rendered_text

    # Two compositions of the same labels serialise identically.
    assert _rendered(learning_comparison_document(_comparison(_labels(cases)))) == rendered_text


def test_scripted_and_unmeasured_are_reported_separately() -> None:
    """The receipt is scripted everywhere and states the figures it did not measure."""
    comparison = _comparison()
    document = learning_comparison_document(comparison)

    for observation in comparison.observations:
        assert observation.scripted is True
        assert observation.live_disposition == "unmeasured"
    assert document["scripted"] is True
    assert document["live_disposition"] == "unmeasured"

    assert tuple(cast("list[str]", document["scripted_evidence"])) == SCRIPTED_EVIDENCE
    assert "benchmark-inference --scenario learning --mode scripted" in SCRIPTED_EVIDENCE
    assert any("pytest" in command for command in SCRIPTED_EVIDENCE)

    unmeasured = tuple(cast("list[str]", document["unmeasured"]))
    assert unmeasured == UNMEASURED_STATEMENTS
    assert any("latency" in line for line in unmeasured)
    assert any("token" in line for line in unmeasured)
    assert any("spend" in line for line in unmeasured)
    assert all(line.startswith("no live ") for line in unmeasured)

    # No measurement field or measured disposition reaches the document.
    rendered = _rendered(document)
    assert '"measured"' not in rendered
    for absent in ("timings", "usage", "spend_micros", "percentile", "p95"):
        assert absent not in rendered


def test_the_recommended_experiment_is_held_without_live_approval() -> None:
    """The receipt names one experiment and records why this base may not run it."""
    comparison = _comparison()
    document = learning_comparison_document(comparison)

    assert comparison.recommended_next_experiment == NEXT_EXPERIMENT
    assert document["recommended_next_experiment"] == "live_paired_learning_measurement"
    assert comparison.hold_reason in HOLD_REASONS
    assert document["hold_reason"] == "no_live_approval"

    rendered = _rendered(document).lower()
    for word in FORBIDDEN_CLAIM_WORDS:
        assert word not in rendered, f"the receipt makes a {word} claim"

    with pytest.raises(ValueError, match="the one closed label"):
        replace(comparison, recommended_next_experiment="faster_provider")
    with pytest.raises(ValueError, match="hold_reason is a closed reason"):
        replace(comparison, hold_reason="the budget felt tight")


def test_the_evidence_document_joins_the_run_rows_to_the_comparison() -> None:
    """The evidence document matches the run's cases to the comparison's and refuses a mismatch."""
    run = _run()
    comparison = _comparison()
    document = learning_evidence_document(run, comparison)

    assert set(document) == EVIDENCE_KEYS
    assert document["case_count"] == len(comparison.case_ids) == len(run.rows) == 5
    assert document["report"] == dict(run.document)
    assert document["comparison"] == learning_comparison_document(comparison)

    report = cast("Mapping[str, object]", document["report"])
    rows = cast("list[object]", report["rows"])
    assert all(isinstance(row, dict) for row in rows)
    row_cases = {cast("Mapping[str, object]", row)["case_id"] for row in rows}
    compared = cast("Mapping[str, object]", document["comparison"])
    assert row_cases == set(cast("list[str]", compared["case_ids"]))

    # The analysis registry names other cases, so joining its run to this receipt is refused.
    with pytest.raises(ValueError, match="same cases"):
        learning_evidence_document(_run(Scenario.ANALYSIS), comparison)


def test_the_learning_benchmark_command_still_emits_five_rows_and_exit_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The learning command keeps its five rows, its document and its exit code."""
    report = tmp_path / "learning.json"
    status = dev_cli.main(
        [
            "benchmark-inference",
            "--scenario",
            "learning",
            "--mode",
            "scripted",
            "--report",
            str(report),
        ]
    )
    assert status == dev_cli.EXIT_OK == 0

    summary = json.loads(capsys.readouterr().out)
    assert summary["scenario"] == "learning"
    assert summary["mode"] == "scripted"
    assert summary["scripted"] is True
    assert summary["cases"] == summary["rows"] == 5
    assert summary["completed"] == 5
    assert summary["failed"] == 0
    assert summary["unmeasured"] == 5
    assert summary["spent_micros"] == 0

    written = json.loads(report.read_text(encoding="utf-8"))
    assert written == dict(_run().document)
    rows = written["rows"]
    assert len(rows) == 5
    assert sorted(row["case_id"] for row in rows) == sorted(CASE_IDS)
    assert {row["outcome"] for row in rows} == {"complete"}
    assert {row["scripted"] for row in rows} == {True}
    assert {row["live_disposition"] for row in rows} == {"unmeasured"}


def test_the_composition_imports_no_transport_and_opens_no_socket() -> None:
    """The composition imports the report alias only, and composing it raises no socket event."""
    imports = _runtime_imports(MODULE_PATH)
    assert imports <= ALLOWED_IMPORTS, (
        f"the composition imports {', '.join(sorted(imports - ALLOWED_IMPORTS))}"
    )
    assert "roleward.dev.benchmark_inference" not in imports
    for name in imports:
        assert not name.startswith(FORBIDDEN_IMPORT_PREFIXES), f"the composition imports {name}"

    source = MODULE_PATH.read_text(encoding="utf-8")
    referenced = _referenced_names(MODULE_PATH)
    for marker in ("Popen", "open", "read_bytes", "read_text", "socket", "system", "urlopen"):
        assert marker not in referenced, f"the composition references {marker}"
    assert "socket" not in _runtime_imports(MODULE_PATH)
    assert source.startswith('"""'), "the module documents its contract first"

    events: list[str] = []

    def observe(event: str, _arguments: tuple[object, ...]) -> None:
        """Record one socket or process audit event the composition must never raise."""
        if event.startswith(("socket.", "subprocess.", "os.system")):
            events.append(event)

    # `sys.addaudithook` cannot be removed once installed, so the hook records only the events the
    # composition is forbidden to raise and every later test in the session shares it unchanged.
    sys.addaudithook(observe)
    comparison = _comparison()
    learning_comparison_document(comparison)
    learning_evidence_document(_run(), comparison)
    assert events == [], f"the composition raised audit events: {', '.join(events)}"
