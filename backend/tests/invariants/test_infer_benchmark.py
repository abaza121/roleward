"""INF-C04: the reproducible scripted inference benchmark entry point.

`roleward.dev benchmark-inference` is the one command CP-INFER-1 and CP-INFER-2 run before any
promotion claim. These tests pin the card's contract:

* **Closed options.** The developer CLI exposes `--scenario`, `--mode`, `--variant`, `--transport`,
  `--report` and the two live ceilings, and the existing commands keep their output and exit codes.
* **Deterministic offline runs.** Two scripted runs of the same scenario produce byte-identical
  reports, and the injected scripted clock means no test reads a wall clock or sleeps.
* **Every labelled case is covered.** A run emits exactly one row per registry case, and a row's
  case and version come from the registry rather than from the run.
* **Honest labelling.** Every scripted row is `scripted` and `unmeasured` with a closed reason, a
  scripted gain stays a scripted gain, and no document carries a winner, score or promotable field.
* **Failures stay rows.** An invalid recorded answer becomes a failed row with its closed reason and
  its failure counted; it is never dropped.
* **No live call without approval.** `--mode live` without the approval flag exits non-zero, makes
  zero gateway calls and writes no report.
* **Isolated output.** A named report is written atomically to that path and nothing else; without
  `--report` nothing is written at all.
* **Redaction.** Rows carry identifiers, closed labels, counts, timings and usage only: no prompt,
  response, excerpt, URL or learner datum.

Everything here is offline: the suite's autouse socket guard stays in force, the scripted replay
gateway answers from the reviewed expectation documents, and no test constructs a live gateway.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Final, cast

import pytest

from roleward.adapters.llm.capabilities import SCRIPTED_CAPABILITIES
from roleward.dev import benchmark_inference
from roleward.dev import cli as dev_cli
from roleward.dev.benchmark_inference import (
    BenchmarkRequest,
    BenchmarkRun,
    Mode,
    Scenario,
    ScriptedClock,
    Transport,
    Variant,
)
from roleward.dev.inference_report import SAMPLE_TOO_SMALL, paired_delta, summarise
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.ports.model_gateway import (
    Capabilities,
    GenerationLimits,
    ModelGatewayError,
    ModelResult,
    TutorStream,
)

#: The reviewed evaluations root every fixture reader uses.
EVALUATIONS_ROOT: Final[Path] = benchmark_inference.DEFAULT_EVALUATIONS_ROOT_PATH

#: The inference case registries the benchmark reads.
CASES_ROOT: Final[Path] = benchmark_inference.DEFAULT_CASES_ROOT

#: The closed key set a report row carries; no key outside it may appear.
ROW_KEYS: Final[frozenset[str]] = frozenset(
    {
        "case_id",
        "case_version",
        "counts",
        "live_disposition",
        "notes",
        "outcome",
        "sample_index",
        "scripted",
        "strategy",
        "timings",
        "transport",
        "unmeasured_reason",
        "usage",
        "variant",
    }
)

#: Words that would turn the document into a promotion claim or carry private text.
FORBIDDEN_DOCUMENT_FRAGMENTS: Final[tuple[str, ...]] = (
    "://",
    "Authorization",
    "Bearer",
    "winner",
    "promotable",
    "promotion",
    "significant",
    "best_variant",
)


def _request(
    *,
    scenario: Scenario = Scenario.ANALYSIS,
    mode: Mode = Mode.SCRIPTED,
    variant: Variant = Variant.BASELINE,
    transport: Transport = Transport.BUFFERED,
    report_path: Path | None = None,
    max_calls: int | None = None,
    max_spend_micros: int | None = None,
    live_approved: bool = False,
) -> BenchmarkRequest:
    """Build one scripted analysis request, with any field replaced by a test.

    Args:
        scenario: Case family to run.
        mode: Scripted replay or an approved live run.
        variant: Arm to execute.
        transport: Transport the single-task arm uses.
        report_path: File the command would write, or `None` for a pathless run.
        max_calls: Live call ceiling, or `None` for an offline run.
        max_spend_micros: Live spend ceiling in integer micro-USD, or `None`.
        live_approved: Whether the operator passed the explicit live approval flag.

    Returns:
        The request, defaulting to the buffered baseline over the analysis cases with no report.
    """
    return BenchmarkRequest(
        scenario=scenario,
        mode=mode,
        variant=variant,
        transport=transport,
        report_path=report_path,
        max_calls=max_calls,
        max_spend_micros=max_spend_micros,
        live_approved=live_approved,
    )


def _scripted_gateway(request: BenchmarkRequest) -> benchmark_inference.ReplayGateway:
    """Build the replay gateway one scripted request runs through.

    Args:
        request: Request whose scenario decides which cases are replayed.

    Returns:
        The replay gateway over that scenario's cases.
    """
    return benchmark_inference.ReplayGateway(
        benchmark_inference.load_cases(CASES_ROOT, request.scenario)
    )


def _run(request: BenchmarkRequest, *, clock: ScriptedClock | None = None) -> BenchmarkRun:
    """Run one scripted request through the pure runner.

    Args:
        request: Request to execute.
        clock: Scripted clock to inject, or `None` for a default one.

    Returns:
        The run, whose rows and canonical document the assertions read.
    """
    return benchmark_inference.run_benchmark(
        request,
        cases_root=CASES_ROOT,
        clock=clock if clock is not None else ScriptedClock(),
        gateway=_scripted_gateway(request),
    )


def _document_rows(document: Mapping[str, object]) -> list[Mapping[str, object]]:
    """Return the rendered rows of one canonical report document.

    Args:
        document: Canonical document the runner produced.

    Returns:
        The rows, each a mapping of the contract's closed keys.

    Raises:
        AssertionError: If the document does not render its rows as objects.
    """
    rendered = document["rows"]
    assert isinstance(rendered, list)
    items = cast("list[object]", rendered)
    assert all(isinstance(item, dict) for item in items)
    return [cast("Mapping[str, object]", item) for item in items]


def _case_ids(scenario: Scenario) -> list[str]:
    """Read one registry's case identifiers without the production loader.

    Args:
        scenario: Case family whose registry is read.

    Returns:
        The case identifiers in registry order.
    """
    filename = benchmark_inference.MANIFEST_FILENAMES[scenario.value]
    document = json.loads((CASES_ROOT / filename).read_text(encoding="utf-8"))
    return [case["case_id"] for case in document["cases"]]


class _RefusingGateway:
    """Model gateway that refuses every request as invalid JSON, recording each call."""

    def __init__(self) -> None:
        """Start a gateway that has made no call."""
        self.calls = 0

    def capabilities(self) -> Capabilities:
        """Report the scripted capability record, since nothing was measured.

        Returns:
            The fixture capability record.
        """
        return SCRIPTED_CAPABILITIES

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse a stream, which this stub never produces.

        Args:
            task: Task slug the caller asked for; unused.
            context: Request context; unused.
            limits: Generation budget; unused.

        Raises:
            NotImplementedError: Always.
        """
        raise NotImplementedError("the refusing gateway answers no stream")

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Refuse the request with the closed `json_syntax` failure kind.

        Args:
            task: Task slug the benchmark asked for, recorded on the failure.
            context: Request context; unused.
            output_schema: Strict model the answer would have had to satisfy.
            limits: Generation budget; unused.

        Raises:
            ModelGatewayError: Always, as invalid JSON before schema validation.
        """
        del context, limits
        self.calls += 1
        raise ModelGatewayError(
            ErrorCode.INVALID_MODEL_OUTPUT,
            "the recorded answer is not JSON",
            details={
                "task": task,
                "prompt_version": "v1",
                "output_schema": output_schema.__name__,
                "call_index": 0,
                "attempts": 1,
                "failure_kind": "json_syntax",
            },
            retryable=False,
        )


def test_help_lists_the_scenario_mode_variant_transport_and_report_options(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`--help` exits 0 and names every option the card requires."""
    with pytest.raises(SystemExit) as exited:
        dev_cli.main(["benchmark-inference", "--help"])
    assert exited.value.code == 0
    printed = capsys.readouterr().out
    for option in (
        "--scenario",
        "--mode",
        "--variant",
        "--transport",
        "--report",
        "--max-calls",
        "--max-spend-micros",
        "--i-approve-live-spend",
    ):
        assert option in printed


def test_the_scripted_analysis_run_is_byte_identical_across_two_runs(tmp_path: Path) -> None:
    """Two scripted analysis runs write the same canonical bytes."""
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    for report in (first, second):
        status = dev_cli.main(
            [
                "benchmark-inference",
                "--scenario",
                "analysis",
                "--mode",
                "scripted",
                "--report",
                str(report),
            ]
        )
        assert status == dev_cli.EXIT_OK
    assert first.read_bytes() == second.read_bytes()


def test_the_scripted_learning_run_covers_every_labelled_case(tmp_path: Path) -> None:
    """A learning run emits exactly one row per registry case and version."""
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
    assert status == dev_cli.EXIT_OK
    rows = json.loads(report.read_text(encoding="utf-8"))["rows"]
    expected = _case_ids(Scenario.LEARNING)
    assert sorted(row["case_id"] for row in rows) == sorted(expected)
    assert len(rows) == len(expected)
    assert {row["case_version"] for row in rows} == {1}
    assert {row["outcome"] for row in rows} == {"complete"}


def test_every_row_is_scripted_and_unmeasured() -> None:
    """Every row of a scripted run is labelled a replay, never a live measurement."""
    run = _run(_request())
    assert len(run.rows) == len(_case_ids(Scenario.ANALYSIS))
    assert {row.case_id for row in run.rows} == set(_case_ids(Scenario.ANALYSIS))
    for row in run.rows:
        assert row.scripted is True
        assert row.live_disposition == "unmeasured"
        assert row.unmeasured_reason == "scripted_replay"
    for rendered in _document_rows(run.document):
        assert rendered["scripted"] is True
        assert rendered["live_disposition"] == "unmeasured"
        assert rendered["unmeasured_reason"] == "scripted_replay"


def test_a_scripted_gain_is_labelled_and_cannot_be_promoted() -> None:
    """A faster scripted arm stays scripted, unmeasured and without a promotion surface."""
    baseline = _run(_request(), clock=ScriptedClock(step_ns=20_000_000))
    diagnostic = _run(
        _request(variant=Variant.STREAMING, transport=Transport.DIAGNOSTIC),
        clock=ScriptedClock(step_ns=1_000_000),
    )
    comparison = paired_delta(baseline.rows, diagnostic.rows)
    assert comparison.case_count == len(baseline.rows)
    assert comparison.p50_delta_ms is not None
    # The two scripted clocks make the diagnostic arm look faster on every case, which is
    # exactly why the gain is unreportable: both figures are replay timings, not measurements.
    assert all(pair.delta_ms < 0 for pair in comparison.pairs)
    assert comparison.p50_delta_ms < 0
    for row in (*baseline.rows, *diagnostic.rows):
        assert row.scripted is True
        assert row.live_disposition == "unmeasured"
    for run in (baseline, diagnostic):
        assert set(run.document) == {"document", "rows", "schema_version"}
        rendered = json.dumps(run.document)
        for fragment in FORBIDDEN_DOCUMENT_FRAGMENTS:
            assert fragment not in rendered
        assert {arm.p95_reason for arm in summarise(run.rows)} == {SAMPLE_TOO_SMALL}
        assert all(arm.p95_ms is None for arm in summarise(run.rows))


def test_an_invalid_model_output_is_recorded_as_a_failed_row() -> None:
    """A refused answer becomes a failed row with its closed reason and its count."""
    gateway = _RefusingGateway()
    run = benchmark_inference.run_benchmark(
        _request(),
        cases_root=CASES_ROOT,
        clock=ScriptedClock(),
        gateway=gateway,
    )
    assert gateway.calls == len(run.rows)
    assert len(run.rows) == len(_case_ids(Scenario.ANALYSIS))
    for row in run.rows:
        assert row.outcome == "failed"
        assert row.counts.schema_failures == 1
        assert row.notes == "failed:json_syntax"
        assert row.scripted is True
        assert row.unmeasured_reason == "scripted_replay"
    # A failure stays in the document and in its arm's completion rate.
    assert len(_document_rows(run.document)) == len(run.rows)
    summary = summarise(run.rows)[0]
    assert (summary.sample_count, summary.completed_count) == (len(run.rows), 0)


def test_live_without_the_approval_flag_makes_zero_gateway_calls_and_exits_non_zero(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unapproved live run refuses before a gateway exists and writes no report."""
    constructed: list[str] = []

    def _refuse_to_build(
        request: BenchmarkRequest, cases_root: Path
    ) -> benchmark_inference.ReplayGateway:
        """Record that a gateway was asked for, which the refusal path must never do.

        Args:
            request: The live request the command built.
            cases_root: Case registries the request would read.

        Raises:
            AssertionError: Always, because an unapproved live run must construct no gateway.
        """
        del cases_root
        constructed.append(request.mode.value)
        raise AssertionError("an unapproved live run must construct no gateway")

    monkeypatch.setattr(benchmark_inference, "_gateway_for", _refuse_to_build)
    report = tmp_path / "live.json"
    status = dev_cli.main(["benchmark-inference", "--mode", "live", "--report", str(report)])
    assert status == benchmark_inference.EXIT_REFUSED
    assert constructed == []
    assert not report.exists()
    assert "--i-approve-live-spend" in capsys.readouterr().err
    # Approval without both positive ceilings is refused the same way.
    assert dev_cli.main(["benchmark-inference", "--mode", "live", "--i-approve-live-spend"]) != 0
    assert constructed == []


def test_the_report_is_written_atomically_to_the_named_path_only(tmp_path: Path) -> None:
    """A named report is the only file a run writes, and a refused path writes nothing."""
    report = tmp_path / "benchmark.json"
    status = dev_cli.main(
        ["benchmark-inference", "--scenario", "analysis", "--report", str(report)]
    )
    assert status == dev_cli.EXIT_OK
    assert sorted(item.name for item in tmp_path.iterdir()) == ["benchmark.json"]
    document = json.loads(report.read_text(encoding="utf-8"))
    assert document["document"] == "roleward.inference-report"
    assert len(_document_rows(document)) == len(_case_ids(Scenario.ANALYSIS))
    # Without --report the command writes nothing anywhere.
    quiet = tmp_path / "quiet"
    quiet.mkdir()
    assert dev_cli.main(["benchmark-inference", "--scenario", "analysis"]) == dev_cli.EXIT_OK
    assert list(quiet.iterdir()) == []
    # An existing directory is refused.
    directory = tmp_path / "directory"
    directory.mkdir()
    assert dev_cli.main(["benchmark-inference", "--report", str(directory)]) != 0
    assert list(directory.iterdir()) == []
    # A path inside a test fixture is refused.
    fixture = tmp_path / "tests" / "fixtures"
    fixture.mkdir(parents=True)
    refused = fixture / "report.json"
    assert dev_cli.main(["benchmark-inference", "--report", str(refused)]) != 0
    assert not refused.exists()


def test_the_document_carries_no_prompt_response_url_or_learner_datum() -> None:
    """The document holds identifiers, closed labels, counts, timings and usage only."""
    run = _run(_request())
    rendered = json.dumps(run.document)
    for fragment in FORBIDDEN_DOCUMENT_FRAGMENTS:
        assert fragment not in rendered
    for row in _document_rows(run.document):
        assert set(row) == ROW_KEYS
    expectations = json.loads(
        (CASES_ROOT / "analysis-expectations.json").read_text(encoding="utf-8")
    )["expectations"]
    quoted = expectations[0]["acceptable_spans"][0]["text"]
    skill = expectations[0]["required_skills"][0]
    job_text = (EVALUATIONS_ROOT / "scenarios" / "backend-01" / "job.txt").read_text(
        encoding="utf-8"
    )
    assert quoted not in rendered
    assert skill not in rendered
    assert job_text.splitlines()[0] not in rendered


def test_the_existing_dev_commands_keep_their_output_and_exit_codes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The sibling developer commands still print one summary line and keep their exits."""
    assert dev_cli.main(["check-fixtures"]) == dev_cli.EXIT_OK
    fixtures = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert fixtures["command"] == "check-fixtures"
    assert fixtures["status"] == "clean"
    assert fixtures["scenarios"] == 3
    assert dev_cli.main(["export-schemas", "--check"]) == dev_cli.EXIT_OK
    assert dev_cli.main(["export-openapi", "--check"]) == dev_cli.EXIT_OK
    with pytest.raises(SystemExit) as exited:
        dev_cli.main([])
    assert exited.value.code == 2
