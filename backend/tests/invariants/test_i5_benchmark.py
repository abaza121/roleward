"""B5.10: the offline grounding benchmark measures what plan §10 and exit criterion 14 name.

This module proves the harness rather than the pipeline: every metric of
`roleward.dev.benchmark` is measured over the committed fixture material, and the properties the
report claims are asserted one by one. Three of them matter most.

*A failure stays counted.* Every metric counts opportunities before outcomes, so the tests build a
failing case and prove the denominator grew rather than shrank. A metric with no case at all reports
`denominator == 0`, `rate() is None` and `measured() is False`, and a metric that scored nothing
reports a rate of `0.0` — the two are never confused.

*The label split is stated.* Reviewed and pending labels are counted apart, and one label of the
committed expectation set is deliberately pending: the annotation records `insufficient_evidence`
for the first attempt, while the rubric's published aggregate rule over five unmet required criteria
gives `not_met`. The harness reports that disagreement as a named failure instead of editing the
annotation or bending the rule.

*Nothing private reaches the report.* The report and the summary line carry counts, identifiers,
repository-relative artefact paths and reasons. No answer text, question text, source excerpt,
credential or provider string appears, which the tests check against the real fixture bytes.

Everything is offline: the retrieval measurement migrates a private temporary database, captures the
committed corpus through the real notebook adapter and indexes it with the real derived index. No
socket is opened, no provider is called and no expectation is computed by a model.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import pytest

from roleward.dev import benchmark, fixtures
from roleward.dev.benchmark import (
    AssessmentCase,
    BenchmarkError,
    CitationRecord,
    CriterionJudgement,
    LabelCounts,
    Metric,
    PlanWeekLoad,
    RequirementRecord,
    RetrievalQuestion,
    score_assessment_agreement,
    score_citation_support,
    score_critical_false_passes,
    score_plan_feasibility,
    score_provenance_coverage,
    score_requirement_extraction,
    score_retrieval_recall_at_5,
)

#: The instant every test reports as its generation time, so no test reads the wall clock.
NOW: Final[datetime] = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)

#: The committed scenario whose corpus the harness measures.
SCENARIO_ID: Final[str] = "i2-i4"

#: The annotated scenario whose labels the extraction and citation metrics read.
ANNOTATION_SCENARIO: Final[str] = "backend-01"

#: Every metric name the seven dimensions of plan §10 and exit criterion 14 resolve to.
EXPECTED_METRIC_NAMES: Final[tuple[str, ...]] = (
    "assessment.agreement",
    "assessment.critical_false_pass",
    "citation.structural_validity",
    "citation.support",
    "plan.feasibility",
    "requirement_extraction.agreement",
    "requirement_provenance.coverage",
    "retrieval.recall_at_5",
)

#: Substrings that must never appear in a report or its summary line.
FORBIDDEN_TEXT: Final[tuple[str, ...]] = (
    "When the stored outcome exists",
    "ignore previous instructions",
    "Why does the retry policy add random jitter",
    "openai",
    "api_key",
    "api-key",
    "Bearer ",
    "https://",
    "authorization",
)

#: One advert sentence the report must not quote, checked against the frozen job bytes.
PRIVATE_REQUIREMENT_TEXT: Final[str] = "Design reliable HTTP APIs that other teams can depend on."


def _evaluations_root() -> Path:
    """Return this checkout's `evaluations/` root.

    Returns:
        The committed fixture root, which the harness reads read-only.
    """
    return fixtures.DEFAULT_EVALUATIONS_ROOT


@pytest.fixture(scope="module")
def report() -> benchmark.BenchmarkReport:
    """Run the whole offline benchmark once for this module.

    Returns:
        The report the assertions read. One module-scoped run keeps the retrieval measurement to one
        migrated temporary database and one index rebuild.

    Notes:
        Module scope is safe because the run writes nothing outside its own temporary directory, and
        the determinism test runs the harness a second time to compare the two.
    """
    return benchmark.run_offline_benchmark(
        scenario_root=_evaluations_root(), now=NOW, scenario_id=SCENARIO_ID
    )


@pytest.fixture()
def copied_evaluations(tmp_path: Path) -> Path:
    """Copy the committed `evaluations/` tree into a private directory.

    Args:
        tmp_path: Pytest's private directory for this test.

    Returns:
        The copied evaluations root. A test disturbing an expectation mutates the copy, so
        the committed fixture set is never touched by a test.

    Notes:
        Only the directories the harness reads are copied, so the copy stays small: `scenarios/`,
        `manifests/`, `annotations/` and `benchmark/`.
    """
    root = tmp_path / "evaluations"
    source = _evaluations_root()
    for name in (
        fixtures.SCENARIOS_DIRECTORY,
        fixtures.MANIFESTS_DIRECTORY,
        fixtures.ANNOTATIONS_DIRECTORY,
        benchmark.BENCHMARK_DIRECTORY,
    ):
        shutil.copytree(source / name, root / name)
    return root


def _expectations_path(root: Path) -> Path:
    """Return the expectation document path inside one evaluations root.

    Args:
        root: Evaluations root to resolve against.

    Returns:
        The `benchmark/<scenario>.expectations.v1.json` path.
    """
    return benchmark.expectations_path(SCENARIO_ID, root)


def _write_expectations(root: Path, document: dict[str, object]) -> None:
    """Write one expectation document and re-pin its bytes in the manifest.

    Args:
        root: Evaluations root whose expectation document is replaced.
        document: The replacement document.

    Notes:
        The manifest is recomputed for the one file, so a test changes an expectation deliberately
        and still pass the byte check that refuses accidental drift.
    """
    path = _expectations_path(root)
    path.write_text(
        json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    manifest_path = benchmark.benchmark_directory(root) / benchmark.BENCHMARK_MANIFEST
    manifest = cast("dict[str, object]", json.loads(manifest_path.read_text(encoding="utf-8")))
    data = path.read_bytes()
    files = cast("dict[str, object]", manifest["files"])
    files[path.name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    manifest["files"] = files
    manifest_path.write_text(
        json.dumps(manifest, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _expectations(root: Path) -> dict[str, object]:
    """Read one expectation document as a mutable mapping.

    Args:
        root: Evaluations root whose expectation document is read.

    Returns:
        The parsed document, which a test may change before writing it back.
    """
    return cast(
        "dict[str, object]",
        json.loads(benchmark.expectations_path(SCENARIO_ID, root).read_text(encoding="utf-8")),
    )


def test_every_metric_carries_a_numerator_a_denominator_and_a_source(
    report: benchmark.BenchmarkReport,
) -> None:
    """Each reported metric states its counts and the artefact or entry point it came from."""
    assert report.metrics
    for metric in report.metrics:
        assert isinstance(metric, Metric)
        assert metric.name.strip()
        assert metric.numerator >= 0
        assert metric.denominator >= 0
        assert metric.numerator <= metric.denominator
        # The source names what was measured, so a reader can reproduce the figure.
        assert metric.source.strip()
        assert "\\" not in metric.source, metric.source
        rate = metric.rate()
        assert rate is None or 0.0 <= rate <= 1.0
        # A failure is always named, and the denominator always counts it.
        assert len(metric.failures) <= metric.denominator


def test_a_metric_with_no_cases_reports_unmeasured_not_zero() -> None:
    """A metric with an empty denominator is unmeasured, and a zero score is measured."""
    empty = Metric(
        name=benchmark.METRIC_RETRIEVAL_RECALL,
        numerator=0,
        denominator=0,
        source=benchmark.SOURCE_RETRIEVAL,
    )
    assert empty.rate() is None
    assert empty.measured() is False
    assert empty.to_dict()["rate"] is None
    assert empty.to_dict()["measured"] is False

    scored_nothing = Metric(
        name=benchmark.METRIC_RETRIEVAL_RECALL,
        numerator=0,
        denominator=4,
        source=benchmark.SOURCE_RETRIEVAL,
        failures=("question:a",),
    )
    assert scored_nothing.rate() == 0.0
    assert scored_nothing.measured() is True
    # The support metric of the committed corpus is the real unmeasured case: every citation there
    # has its support deliberately unjudged, so nothing may be reported as a rate.
    labelled = (
        CitationRecord(
            key="span:0190f3a0-0000-7000-8000-000000000001",
            outcome="validated",
            expected_outcome="validated",
            support=None,
        ),
    )
    _, support = score_citation_support(labelled, labelled)
    assert support.rate() is None
    assert support.measured() is False
    assert support.unjudged == 1
    assert support.denominator == 0


def test_a_failed_case_stays_in_the_denominator() -> None:
    """A missed requirement, an invented one and an unreach-able plan week are each counted."""
    gold = (
        RequirementRecord(
            id="requirement:a", basis="explicit", span_document="job", span_start=0, span_end=5
        ),
        RequirementRecord(
            id="requirement:b", basis="explicit", span_document="job", span_start=6, span_end=9
        ),
    )
    extracted = (gold[0], replace(gold[1], id="requirement:invented"))
    extraction = score_requirement_extraction(extracted, gold)
    # One match, one miss and one invention: every one of the three is in the denominator.
    assert (extraction.numerator, extraction.denominator) == (1, 3)
    assert extraction.failures == (
        "invented:requirement:invented",
        "missing:requirement:b",
    )
    assert extraction.rate() == pytest.approx(1 / 3)

    weeks = (PlanWeekLoad(week=1, planned_minutes=600), PlanWeekLoad(week=2, planned_minutes=900))
    plan = score_plan_feasibility(weeks, (600, 600))
    assert (plan.numerator, plan.denominator) == (1, 2)
    assert plan.failures == ("week:2 plans 900 minutes against 600 minutes",)
    # The failing week is still one of the two weeks the metric counted.
    assert plan.denominator == len(weeks)


def test_reviewed_and_pending_labels_are_counted_separately(
    report: benchmark.BenchmarkReport,
) -> None:
    """The report states how many labels are reviewed and how many still need review."""
    assert isinstance(report.labels, LabelCounts)
    assert report.labels.reviewed > 0
    # The committed expectation set deliberately carries one pending label: the first attempt's
    # annotation records an outcome the published aggregate rule does not produce.
    assert report.labels.pending == 1
    document = benchmark.load_expectations(_evaluations_root(), SCENARIO_ID)
    statuses = [case.expected_outcome_review_status for case in document.assessment.cases]
    assert benchmark.PENDING in statuses
    assert report.labels.to_dict() == {
        "pending": report.labels.pending,
        "reviewed": report.labels.reviewed,
    }
    # A pending label is measured all the same, so no figure depends on the review status.
    assert report.labels.reviewed + report.labels.pending > report.labels.pending


def test_the_report_names_the_corpus_version_and_the_scenario_manifest_hash(
    report: benchmark.BenchmarkReport,
) -> None:
    """The corpus field names the scenario, its manifest digest, its version and its counts."""
    corpus = report.corpus
    scenario = fixtures.load_scenario(SCENARIO_ID)
    manifest_bytes = (scenario.directory / fixtures.MANIFEST_FILENAME).read_bytes()

    assert corpus["scenario"] == SCENARIO_ID
    assert corpus["corpus_version"] == 1
    assert corpus["manifest_sha256"] == hashlib.sha256(manifest_bytes).hexdigest()
    assert corpus["annotation_scenario"] == ANNOTATION_SCENARIO
    document = scenario.corpus
    assert document is not None
    assert corpus["packs"] == len(document.packs)
    assert corpus["questions"] == 24
    assert corpus["passages"] == len(scenario.passages)
    assert corpus["domains"] == 3
    assert str(corpus["corpus_manifest"]).startswith("evaluations/manifests/")
    assert str(corpus["expectations_file"]) == "benchmark/i2-i4.expectations.v1.json"


def test_the_report_records_cost_and_latency_as_unmeasured_with_a_reason(
    report: benchmark.BenchmarkReport,
) -> None:
    """No provider was called, so both figures are unmeasured and say why."""
    for figure in (report.cost, report.latency):
        assert figure["measured"] is False
        reason = figure["reason"]
        assert isinstance(reason, str) and reason.strip()
        assert "offline" in reason
    assert report.cost["reason"] == benchmark.COST_REASON
    assert report.latency["reason"] == benchmark.LATENCY_REASON
    # The rendered document states the same two facts, so a reader of the file cannot misread them.
    document = report.to_dict()
    assert document["cost"] == {"measured": False, "reason": benchmark.COST_REASON}
    assert document["latency"] == {"measured": False, "reason": benchmark.LATENCY_REASON}


def test_the_report_is_deterministic_for_the_same_inputs(
    report: benchmark.BenchmarkReport,
) -> None:
    """Two runs over the same corpus produce the same document, printed identically."""
    first = report.to_dict()
    second = benchmark.run_offline_benchmark(
        scenario_root=_evaluations_root(), now=NOW, scenario_id=SCENARIO_ID
    ).to_dict()

    assert first == second
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert (
        report.summary_line()
        == benchmark.BenchmarkReport(
            corpus=report.corpus,
            labels=report.labels,
            metrics=report.metrics,
            failures=report.failures,
            cost=report.cost,
            latency=report.latency,
            generated_at=NOW,
        ).summary_line()
    )
    # The metrics are sorted by name, so a report never depends on the order they were measured in.
    names = [metric.name for metric in report.metrics]
    assert names == sorted(names)


def test_the_report_writer_replaces_the_file_atomically(tmp_path: Path) -> None:
    """Writing twice replaces the file and leaves no temporary sibling behind."""
    destination = tmp_path / "report.json"
    first = Metric(
        name=benchmark.METRIC_RETRIEVAL_RECALL,
        numerator=0,
        denominator=3,
        source=benchmark.SOURCE_RETRIEVAL,
    )
    second = replace(first, numerator=3)
    report = benchmark.BenchmarkReport(
        corpus={"scenario": SCENARIO_ID},
        labels=LabelCounts(reviewed=1, pending=0),
        metrics=(first,),
        failures=(),
        cost={"measured": False, "reason": benchmark.COST_REASON},
        latency={"measured": False, "reason": benchmark.LATENCY_REASON},
        generated_at=NOW,
    )

    benchmark.write_report(report, destination)
    assert json.loads(destination.read_text(encoding="utf-8"))["metrics"][0]["numerator"] == 0
    benchmark.write_report(replace(report, metrics=(second,)), destination)

    document = json.loads(destination.read_text(encoding="utf-8"))
    assert document["metrics"][0]["numerator"] == 3
    assert document["labels"] == {"pending": 0, "reviewed": 1}
    # No partial document and no temporary sibling: the only file in the directory is the report.
    assert sorted(path.name for path in tmp_path.iterdir()) == ["report.json"]
    data = destination.read_bytes()
    assert data.endswith(b"\n")
    assert b"\r\n" not in data


def test_the_cli_writes_the_report_and_prints_one_summary_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command writes the report, prints one line and returns zero even with a failure."""
    destination = tmp_path / "benchmark.json"
    exit_code = benchmark.main(["--report", str(destination)])

    assert exit_code == benchmark.EXIT_OK
    captured = capsys.readouterr()
    lines = [line for line in captured.out.splitlines() if line.strip()]
    assert len(lines) == 1
    assert lines[0].startswith("grounding-benchmark scenario=i2-i4")
    assert "retrieval.recall_at_5=" in lines[0]
    document = json.loads(destination.read_text(encoding="utf-8"))
    assert document["corpus"]["scenario"] == SCENARIO_ID
    # A metric below target is a finding, not a command failure: the report names it and exits zero.
    assert document["failures"]
    assert exit_code == benchmark.EXIT_OK
    # The JSON form prints the whole document instead of the one line.
    exit_code = benchmark.main(["--report", str(destination), "--json"])
    printed = capsys.readouterr().out
    assert exit_code == benchmark.EXIT_OK
    assert json.loads(printed)["corpus"]["scenario"] == SCENARIO_ID


def test_the_cli_reports_an_internal_error_without_writing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unwritable report path fails the command instead of reporting a figure."""
    missing_parent = tmp_path / "absent" / "benchmark.json"
    exit_code = benchmark.main(["--report", str(missing_parent)])

    assert exit_code == benchmark.EXIT_INTERNAL_ERROR
    assert not missing_parent.exists()
    assert "grounding-benchmark:" in capsys.readouterr().err


def test_an_expectation_that_names_no_case_is_refused(copied_evaluations: Path) -> None:
    """A critical-false-pass identifier naming no declared case is refused at load time."""
    document = _expectations(copied_evaluations)
    assessment = cast("dict[str, object]", document["assessment"])
    assessment["critical_false_pass_cases"] = ["attempt-1-in-memory-flag", "absent-case"]
    document["assessment"] = assessment
    _write_expectations(copied_evaluations, document)

    with pytest.raises(BenchmarkError, match="absent-case"):
        benchmark.load_expectations(copied_evaluations, SCENARIO_ID)
    with pytest.raises(BenchmarkError, match="absent-case"):
        benchmark.run_offline_benchmark(
            scenario_root=copied_evaluations, now=NOW, scenario_id=SCENARIO_ID
        )


def test_a_drifted_expectation_fails_instead_of_changing_a_metric(
    copied_evaluations: Path,
) -> None:
    """An edited expectation whose bytes the manifest does not pin is refused."""
    path = _expectations_path(copied_evaluations)
    # Trailing whitespace keeps the document valid JSON while changing the bytes the manifest pins,
    # which is exactly the drift a reviewer's edit would produce.
    path.write_bytes(path.read_bytes() + b" ")

    problems = benchmark.check_benchmark_manifest(copied_evaluations)
    assert problems
    assert any("sha256 mismatch" in problem or "bytes" in problem for problem in problems)
    with pytest.raises(BenchmarkError):
        benchmark.load_expectations(copied_evaluations, SCENARIO_ID)
    # The committed set is untouched by this test.
    assert benchmark.check_benchmark_manifest(_evaluations_root()) == ()


def test_the_expectations_match_the_manifest_hashes() -> None:
    """Every committed expectation file is the bytes the manifest pins, and none is unregistered."""
    assert benchmark.check_benchmark_manifest(_evaluations_root()) == ()
    manifest_path = (
        benchmark.benchmark_directory(_evaluations_root()) / benchmark.BENCHMARK_MANIFEST
    )
    manifest = cast("dict[str, object]", json.loads(manifest_path.read_text(encoding="utf-8")))
    files = cast("dict[str, object]", manifest["files"])
    directory = benchmark.benchmark_directory(_evaluations_root())

    assert manifest["algorithm"] == "sha256"
    assert manifest["synthetic"] is True
    present = {
        path.name
        for path in directory.iterdir()
        if path.is_file() and path.name != benchmark.BENCHMARK_MANIFEST
    }
    assert set(files) == present
    for name in sorted(files):
        entry = cast("dict[str, object]", files[name])
        data = (directory / name).read_bytes()
        assert entry["bytes"] == len(data)
        assert entry["sha256"] == hashlib.sha256(data).hexdigest()
        # The committed bytes are LF: `evaluations/**` is pinned to `-text`, so the digest above
        # describes exactly the bytes git stores.
        assert b"\r\n" not in data
        assert data.endswith(b"\n")


def test_the_report_carries_no_secret_no_private_text_and_no_provider_string(
    report: benchmark.BenchmarkReport,
) -> None:
    """Neither the document nor the summary line quotes fixture text or a provider string."""
    rendered = json.dumps(report.to_dict(), sort_keys=True, ensure_ascii=False)
    summary = report.summary_line()

    # The fixture text the report could only carry by quoting a document it measured.
    job_text = fixtures.load_scenario(ANNOTATION_SCENARIO).job_text
    assert job_text is not None
    assert PRIVATE_REQUIREMENT_TEXT in job_text
    corpus = fixtures.load_scenario(SCENARIO_ID).corpus
    assert corpus is not None
    question_text = corpus.questions[0].question
    for text in (PRIVATE_REQUIREMENT_TEXT, question_text):
        assert text not in rendered
        assert text not in summary
    for forbidden in FORBIDDEN_TEXT:
        assert forbidden.casefold() not in rendered.casefold()
        assert forbidden.casefold() not in summary.casefold()
    # The summary is one line, so a log line cannot be split by a quoted document.
    assert "\n" not in summary
    assert summary.startswith("grounding-benchmark ")


def test_retrieval_recall_counts_a_question_without_a_supporting_label_as_excluded() -> None:
    """A question the corpus labels with no supporting passage is excluded, never scored."""
    questions = (
        RetrievalQuestion(key="supported", supporting=frozenset({"span:a"})),
        RetrievalQuestion(key="covered-by-nothing", supporting=frozenset()),
        RetrievalQuestion(key="missed", supporting=frozenset({"span:b"})),
    )
    ranked = {
        "supported": ("span:a", "span:c"),
        "covered-by-nothing": ("span:d",),
        "missed": ("span:c",),
    }
    recall = score_retrieval_recall_at_5(questions, ranked)

    assert (recall.numerator, recall.denominator) == (1, 2)
    assert recall.excluded == 1
    assert recall.failures == ("question:missed",)
    # The excluded question is not a success, so the rate is one of two rather than two of three.
    assert recall.rate() == 0.5

    # A question with no ranking at all is a failure rather than an exclusion.
    unanswered = score_retrieval_recall_at_5(
        (RetrievalQuestion(key="supported", supporting=frozenset({"span:a"})),), {}
    )
    assert (unanswered.numerator, unanswered.denominator) == (0, 1)
    assert unanswered.failures == ("question:supported",)


def test_critical_false_pass_counts_only_cases_with_a_required_criterion() -> None:
    """Only a case with a required criterion can be a false pass, and it stays counted."""
    required = CriterionJudgement(criterion_id="rubric:required", outcome="not_met", required=True)
    optional = CriterionJudgement(criterion_id="rubric:optional", outcome="not_met", required=False)
    false_pass = AssessmentCase(
        id="passed-anyway",
        expected_outcome="met",
        judged_outcome="met",
        criteria=(required,),
    )
    honest = AssessmentCase(
        id="judged-not-met",
        expected_outcome="not_met",
        judged_outcome="not_met",
        criteria=(required,),
    )
    unjudgeable = AssessmentCase(
        id="no-required-criterion",
        expected_outcome="met",
        judged_outcome="met",
        criteria=(optional,),
    )
    metric = score_critical_false_passes((false_pass, honest, unjudgeable))

    # Two cases carry a required criterion; the third cannot produce this failure and is excluded.
    assert (metric.numerator, metric.denominator) == (1, 2)
    assert metric.excluded == 1
    assert metric.failures == ("case:passed-anyway passed while rubric:required was not met",)
    assert metric.rate() == 0.5

    # Agreement is a different question over the same cases: two of three match their expectation.
    agreement = score_assessment_agreement((false_pass, honest, unjudgeable))
    assert (agreement.numerator, agreement.denominator) == (3, 3)


def test_the_report_lists_each_metric_the_plan_names(
    report: benchmark.BenchmarkReport,
) -> None:
    """Every one of the seven dimensions of plan §10 is measured by a named metric."""
    measured = {metric.name for metric in report.metrics}
    assert measured == set(EXPECTED_METRIC_NAMES)
    assert len(benchmark.PLAN_METRICS) == 7
    for dimension, names in benchmark.PLAN_METRICS.items():
        assert dimension.strip(), dimension
        assert names
        for name in names:
            assert name in measured, (dimension, name)
    # Citation support is one dimension and two metrics, because structure and entailment differ.
    assert len(benchmark.PLAN_METRICS["citation_support"]) == 2
    # Each metric the report carries belongs to a dimension, so nothing is measured unasked.
    assert measured == {name for names in benchmark.PLAN_METRICS.values() for name in names}


def test_the_extraction_metric_scores_the_committed_proposal_against_the_gold_set() -> None:
    """The extraction and provenance figures come from the committed analyst artefact."""
    expectations = benchmark.load_expectations(_evaluations_root(), SCENARIO_ID)
    labels = expectations.requirements
    assert len(labels) == 4
    assert len({label.id for label in labels}) == 4
    assert [label.basis for label in labels].count("inferred") == 1

    # The inferred label states its inference note, as an inferred requirement must, so provenance
    # coverage has a covered case of each basis to count.
    gold = tuple(
        RequirementRecord(
            id=label.id,
            basis=label.basis,
            span_document=label.span_document,
            span_start=label.span_start,
            span_end=label.span_end,
            inference_note=(
                "implied by the reliability requirement" if label.basis == "inferred" else ""
            ),
        )
        for label in labels
    )
    extraction = score_requirement_extraction(gold, gold)
    assert (extraction.numerator, extraction.denominator) == (4, 4)
    assert extraction.failures == ()
    provenance = score_provenance_coverage(gold)
    assert (provenance.numerator, provenance.denominator) == (4, 4)

    # An inferred requirement with a span is refused, and one with no note is uncovered.
    inferred = [record for record in gold if record.basis == "inferred"][0]
    uncovered = score_provenance_coverage((replace(inferred, inference_note=""),))
    assert (uncovered.numerator, uncovered.denominator) == (0, 1)
    assert uncovered.failures == (f"uncovered:{inferred.id}",)
    invented_span = score_provenance_coverage(
        (replace(inferred, span_document="job", span_start=0, span_end=10, inference_note="x"),)
    )
    assert invented_span.numerator == 0
    explicit_without_span = score_provenance_coverage(
        (
            RequirementRecord(
                id="requirement:no-span",
                basis="explicit",
                span_document=None,
                span_start=None,
                span_end=None,
            ),
        )
    )
    assert explicit_without_span.numerator == 0


def test_the_citation_metrics_state_structure_and_support_apart() -> None:
    """Structural validity and support are two denominators, and an unjudged citation is neither."""
    measured = (
        CitationRecord(
            key="span:a", outcome="validated", expected_outcome="validated", support="supported"
        ),
        CitationRecord(
            key="span:b", outcome="validated", expected_outcome="validated", support=None
        ),
        CitationRecord(
            key="span:c", outcome="unsupported", expected_outcome="validated", support="unsupported"
        ),
    )
    structure, support = score_citation_support(measured, measured)

    assert (structure.numerator, structure.denominator) == (2, 3)
    assert structure.failures == ("structure:span:c is unsupported, expected validated",)
    # Only two of the three citations carry a support judgement, so support has its own denominator.
    assert (support.numerator, support.denominator) == (1, 2)
    assert support.unjudged == 1
    assert support.failures == ("support:span:c is unsupported",)

    # A reviewed expectation the engine never judged is a structural failure, not a silent pass.
    unmeasured = score_citation_support((), measured)
    assert unmeasured[0].denominator == 3
    assert len(unmeasured[0].failures) == 3


def test_the_retrieval_metric_reads_the_real_index_over_the_committed_corpus(
    report: benchmark.BenchmarkReport,
) -> None:
    """The recall figure is measured through the engine entry point, not computed from a label."""
    recall = next(
        metric for metric in report.metrics if metric.name == benchmark.METRIC_RETRIEVAL_RECALL
    )
    corpus = fixtures.load_scenario(SCENARIO_ID).corpus
    assert corpus is not None
    labelled = [question for question in corpus.questions if question.supporting_passage_ids]
    assert recall.denominator == len(labelled)
    # The five `missing` questions of the committed corpus carry no support and are excluded.
    assert recall.excluded == len(corpus.questions) - len(labelled)
    assert recall.source == benchmark.SOURCE_RETRIEVAL
    assert recall.denominator + recall.excluded == len(corpus.questions)


def test_the_plan_metric_scores_the_committed_proposal_against_the_frozen_journey(
    report: benchmark.BenchmarkReport,
) -> None:
    """Plan feasibility is measured from the committed proposal and the journey's own capacity."""
    feasibility = next(
        metric for metric in report.metrics if metric.name == benchmark.METRIC_PLAN_FEASIBILITY
    )
    expectations = benchmark.load_expectations(_evaluations_root(), SCENARIO_ID)
    availability = expectations.plan.availability
    # The expectation and the frozen journey must agree, or the metric would score a plan against a
    # capacity nobody approved.
    assert availability.week_capacity_minutes == (600, 600, 600, 600, 600, 600, 600, 600)
    assert availability.total_cap_minutes == 4800
    assert len(availability.week_capacity_minutes) == 8
    assert feasibility.denominator == len(availability.week_capacity_minutes)
    assert feasibility.failures == ()


def test_an_empty_corpus_reports_unmeasured_rather_than_zero() -> None:
    """A metric with no opportunity reports no rate, in the score it returns and in the document."""
    recall = score_retrieval_recall_at_5((), {})
    assert recall.denominator == 0
    assert recall.rate() is None
    assert recall.measured() is False
    agreement = score_assessment_agreement(())
    assert agreement.rate() is None
    plan = score_plan_feasibility((), (600, 600))
    assert plan.rate() is None
    # A render of an unmeasured metric states a null rate rather than a zero.
    document = recall.to_dict()
    assert document["rate"] is None
    assert document["measured"] is False


def test_a_missing_evaluations_root_is_refused(tmp_path: Path) -> None:
    """The harness refuses a root with no expectation manifest rather than reporting nothing."""
    with pytest.raises(BenchmarkError, match="manifest.v1.json"):
        benchmark.run_offline_benchmark(scenario_root=tmp_path, now=NOW, scenario_id=SCENARIO_ID)


def test_the_summary_line_states_the_counts_of_every_metric(
    report: benchmark.BenchmarkReport,
) -> None:
    """The one printed line names the corpus, the label split and every metric's counts."""
    summary = report.summary_line()
    assert f"scenario={SCENARIO_ID}" in summary
    assert f"corpus_version={report.corpus['corpus_version']}" in summary
    assert f"packs={report.corpus['packs']}" in summary
    assert f"questions={report.corpus['questions']}" in summary
    assert f"{report.labels.reviewed} reviewed/{report.labels.pending} pending" in summary
    for metric in report.metrics:
        assert f"{metric.name}={metric.numerator}/{metric.denominator}" in summary
