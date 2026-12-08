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
* **Reasoning policy is gated.** `--reasoning-effort low` needs the flag, both positive ceilings and
  a profile the provider documents and verifies; a missing item makes zero gateway calls.
* **Every admitted call is reserved and accounted.** A live run reserves before a call and settles
  after it, stops at its call, spend or elapsed ceiling, and settles a timed-out or repaired call as
  unknown rather than as free.
* **Isolated output.** A named report is written atomically to that path and nothing else; without
  `--report` nothing is written at all.
* **Redaction.** Rows carry identifiers, closed labels, counts, timings and usage only: no prompt,
  response, excerpt, URL or learner datum.
* **A comparison is a library surface, not a run.** `comparison_document` renders the eight closed
  keys of a scored comparison deterministically and carries no prompt, excerpt or URL, while the
  scripted analysis command still emits its six rows and its exit code.

Everything here is offline: the suite's autouse socket guard stays in force, the scripted replay
gateway answers from the reviewed expectation documents, and no test constructs a live gateway.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Final, cast

import pytest

from roleward.adapters.llm import inference_diagnostics
from roleward.adapters.llm.capabilities import SCRIPTED_CAPABILITIES
from roleward.adapters.llm.inference_diagnostics import ReasoningEffort
from roleward.adapters.llm.live import LiveFailureKind, LiveProviderError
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
    comparison_document,
)
from roleward.dev.inference_report import (
    P95_MINIMUM_COMPLETED,
    SAMPLE_TOO_SMALL,
    PromotionAssessment,
    PromotionReason,
    assess_promotion,
    paired_delta,
    summarise,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import Usage
from roleward.engine.ports.model_gateway import (
    Capabilities,
    GenerationLimits,
    ModelGateway,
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

#: The closed key set a comparison document carries; no key outside it may appear.
COMPARISON_KEYS: Final[frozenset[str]] = frozenset(
    {
        "baseline",
        "compact_eligible",
        "cost_cap_micros_per_completion",
        "eligible",
        "paired",
        "reasons",
        "required_completed_samples",
        "variant",
    }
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
    reasoning_effort: ReasoningEffort = "default",
    budget: benchmark_inference.BudgetReservation | None = None,
    max_elapsed_ms: int | None = None,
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
        reasoning_effort: Reasoning policy the run compares.
        budget: Reservation port a live run asks before each call, or `None`.
        max_elapsed_ms: Wall-clock ceiling of a live run in milliseconds, or `None`.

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
        reasoning_effort=reasoning_effort,
        budget=budget,
        max_elapsed_ms=max_elapsed_ms,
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


class _ScriptedLiveGateway:
    """Live gateway double: scripted outcomes per call, answered from the reviewed replay.

    A live run is refused at this base, so its admission, accounting and row shape are proved here
    instead: the double answers a call with the reviewed label document, raises one scripted
    failure, or reports the complete usage a provider would have to report. It opens no socket and
    reads no credential, and it counts every call it is asked for.
    """

    def __init__(
        self,
        replay: ModelGateway,
        plan: Sequence[Exception | None] = (),
        reported_usage: Usage | None = None,
    ) -> None:
        """Bind the replay answers, one scripted outcome per call and any reported usage.

        Args:
            replay: Gateway the successful answers come from, so the label document is the reviewed
                one rather than a second copy of it.
            plan: One entry per call in call order: `None` answers with the replayed document and an
                exception is raised instead.
            reported_usage: Usage to report on every successful answer, or `None` to keep the
                replay's unknown usage.
        """
        self.calls = 0
        self._replay = replay
        self._plan = list(plan)
        self._reported_usage = reported_usage

    def capabilities(self) -> Capabilities:
        """Report the scripted capability record, because nothing was measured.

        Returns:
            The fixture capability record.
        """
        return SCRIPTED_CAPABILITIES

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse a stream, which the benchmark never asks a live arm for.

        Args:
            task: Task slug the caller asked for; unused.
            context: Request context; unused.
            limits: Generation budget; unused.

        Raises:
            NotImplementedError: Always.
        """
        raise NotImplementedError("the benchmark generates one buffered answer per case")

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Answer one call with the next scripted outcome, or with the reviewed replay.

        Args:
            task: Task slug the benchmark asked for.
            context: Request context naming the case.
            output_schema: Strict label model the recorded answer satisfies.
            limits: Generation budget the replay records.

        Returns:
            The replayed label document, with the configured usage when one was set.

        Raises:
            Exception: Whatever the scripted outcome for this call is, so a timeout or a repaired
                failure is exercised without a provider.
        """
        index = self.calls
        self.calls += 1
        outcome = self._plan[index] if index < len(self._plan) else None
        if outcome is not None:
            raise outcome
        result = self._replay.generate(task, context, output_schema, limits)
        if self._reported_usage is None:
            return result
        return ModelResult(
            output=result.output,
            prompt_version=result.prompt_version,
            model_version=result.model_version,
            usage=self._reported_usage,
            repairs=result.repairs,
        )


class _RecordingReservation:
    """Reservation double that records every stage it admits and settles, and its answer."""

    def __init__(self, *, admits: bool = True) -> None:
        """Start a port that has admitted and settled nothing.

        Args:
            admits: Whether `reserve` answers True for every stage.
        """
        self.reserved: list[str] = []
        self.settled: list[tuple[str, bool]] = []
        self._admits = admits

    def reserve(self, stage: str) -> bool:
        """Record one stage and answer with the configured admission.

        Args:
            stage: Case identifier the call would belong to.

        Returns:
            The configured admission answer.
        """
        self.reserved.append(stage)
        return self._admits

    def settle(self, stage: str, *, usage_known: bool) -> None:
        """Record what one admitted stage reported.

        Args:
            stage: Case identifier the settled call belonged to.
            usage_known: Whether the provider reported complete usage figures.
        """
        self.settled.append((stage, usage_known))


def _note_facts(note: str) -> dict[str, str]:
    """Read one row's closed note as the key/value facts it states.

    Args:
        note: The row's note, for example `reasoning:low support:supported probe:probe_measured`.

    Returns:
        One value per key the note states, so a test asserts the vocabulary rather than a sentence.
        A standalone label such as `budget_exhausted` states no key and is skipped here, because the
        row's own `unmeasured_reason` already carries it.
    """
    return dict(part.split(":", 1) for part in note.split() if ":" in part)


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
        assert row.notes.startswith("failed:json_syntax ")
        assert "reasoning:default" in row.notes
        assert "usage:unknown" in row.notes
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


def test_low_without_an_approval_flag_makes_zero_gateway_calls(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unapproved `low` live run refuses before a gateway exists and writes no report."""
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
    report = tmp_path / "live-low.json"
    status = dev_cli.main(
        [
            "benchmark-inference",
            "--mode",
            "live",
            "--reasoning-effort",
            "low",
            "--max-calls",
            "2",
            "--max-spend-micros",
            "5000",
            "--report",
            str(report),
        ]
    )
    assert status == benchmark_inference.EXIT_REFUSED
    assert constructed == []
    assert not report.exists()
    assert "--i-approve-live-spend" in capsys.readouterr().err
    # An approved and bounded run whose published profile does not support `low` refuses too, and
    # the runner re-checks it so a caller cannot bypass the command gate.
    gateway = _ScriptedLiveGateway(_scripted_gateway(_request()))
    monkeypatch.setattr(inference_diagnostics, "REASONING_PROFILES", {})
    approved = _request(
        mode=Mode.LIVE,
        live_approved=True,
        max_calls=2,
        max_spend_micros=5_000,
        reasoning_effort="low",
    )
    with pytest.raises(benchmark_inference.BenchmarkRefusal) as caught:
        benchmark_inference.run_benchmark(
            approved, cases_root=CASES_ROOT, clock=ScriptedClock(), gateway=gateway
        )
    assert "reasoning profile" in caught.value.message
    assert gateway.calls == 0


def test_low_without_a_budget_makes_zero_gateway_calls(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An approved `low` run with no spend ceiling, or no reservation port, makes no call."""
    constructed: list[str] = []

    def _refuse_to_build(
        request: BenchmarkRequest, cases_root: Path
    ) -> benchmark_inference.ReplayGateway:
        """Record that a gateway was asked for, which the refusal path must never do.

        Args:
            request: The live request the command built.
            cases_root: Case registries the request would read.

        Raises:
            AssertionError: Always, because a live run without a spend ceiling must construct none.
        """
        del cases_root
        constructed.append(request.mode.value)
        raise AssertionError("a live run without a spend ceiling must construct no gateway")

    monkeypatch.setattr(benchmark_inference, "_gateway_for", _refuse_to_build)
    report = tmp_path / "unbounded.json"
    status = dev_cli.main(
        [
            "benchmark-inference",
            "--mode",
            "live",
            "--reasoning-effort",
            "low",
            "--i-approve-live-spend",
            "--max-calls",
            "2",
            "--report",
            str(report),
        ]
    )
    assert status == benchmark_inference.EXIT_REFUSED
    assert constructed == []
    assert not report.exists()
    assert "--max-spend-micros" in capsys.readouterr().err
    # With no reservation port injected the default port refuses every stage, so the approved run
    # records budget_exhausted rows and never calls the gateway.
    gateway = _ScriptedLiveGateway(_scripted_gateway(_request()))
    run = benchmark_inference.run_benchmark(
        _request(
            mode=Mode.LIVE,
            live_approved=True,
            max_calls=2,
            max_spend_micros=5_000,
            reasoning_effort="low",
        ),
        cases_root=CASES_ROOT,
        clock=ScriptedClock(),
        gateway=gateway,
    )
    assert gateway.calls == 0
    assert (run.admitted_calls, run.spent_micros) == (0, 0)
    assert len(run.rows) == len(_case_ids(Scenario.ANALYSIS))
    assert {row.unmeasured_reason for row in run.rows} == {"budget_exhausted"}


def test_an_approved_run_stops_at_the_call_cap() -> None:
    """An approved run admits exactly its call ceiling and records the rest as exhausted."""
    gateway = _ScriptedLiveGateway(_scripted_gateway(_request()))
    budget = _RecordingReservation()
    run = benchmark_inference.run_benchmark(
        _request(
            mode=Mode.LIVE,
            live_approved=True,
            max_calls=2,
            max_spend_micros=1_000_000,
            reasoning_effort="low",
            budget=budget,
        ),
        cases_root=CASES_ROOT,
        clock=ScriptedClock(),
        gateway=gateway,
    )

    assert gateway.calls == 2
    assert run.admitted_calls == 2
    assert len(run.rows) == len(_case_ids(Scenario.ANALYSIS))
    measured = [row for row in run.rows if row.live_disposition == "measured"]
    assert len(measured) == 2
    assert [row.case_id for row in measured] == budget.reserved
    assert [row.unmeasured_reason for row in run.rows[2:]] == ["budget_exhausted"] * (
        len(run.rows) - 2
    )
    # The replayed answers report no usage, so each admitted call settles as unknown.
    assert budget.settled == [(row.case_id, False) for row in measured]


def test_a_timeout_or_repair_is_admitted_and_settled_conservatively() -> None:
    """A timed-out, rate-limited and repaired call are all charged their whole ceiling."""
    gateway = _ScriptedLiveGateway(
        _scripted_gateway(_request()),
        plan=[
            LiveProviderError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                "synthetic read timeout",
                kind=LiveFailureKind.TIMEOUT,
            ),
            ModelGatewayError(
                ErrorCode.INVALID_MODEL_OUTPUT,
                "synthetic repair failure",
                details={
                    "task": benchmark_inference.REPLAY_TASK,
                    "prompt_version": "v1",
                    "output_schema": "AnalysisReplay",
                    "call_index": 0,
                    "attempts": 2,
                    "failure_kind": "schema",
                },
                retryable=False,
            ),
            LiveProviderError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                "synthetic rate limit",
                kind=LiveFailureKind.RATE_LIMITED,
            ),
        ],
    )
    budget = _RecordingReservation()
    ceiling = benchmark_inference.CONSERVATIVE_CALL_MICROS
    run = benchmark_inference.run_benchmark(
        _request(
            mode=Mode.LIVE,
            live_approved=True,
            max_calls=10,
            max_spend_micros=ceiling * 4,
            reasoning_effort="low",
            budget=budget,
        ),
        cases_root=CASES_ROOT,
        clock=ScriptedClock(),
        gateway=gateway,
    )

    assert gateway.calls == 3
    timed_out, repaired, rate_limited, exhausted = run.rows[:4]
    assert timed_out.counts.timeouts == 1
    assert timed_out.notes.startswith("failed:timeout ")
    assert timed_out.usage.spend_micros is None
    assert _note_facts(timed_out.notes)["failed"] in benchmark_inference.PROVIDER_FAILURE_REASONS
    assert repaired.counts.schema_failures == 1
    assert repaired.notes.startswith("failed:schema ")
    assert repaired.usage.spend_micros is None
    assert rate_limited.counts.rate_limited == 1
    assert rate_limited.notes.startswith("failed:rate_limited ")
    assert exhausted.unmeasured_reason == "budget_exhausted"
    # Unknown usage settles as unknown and charges the conservative ceiling, never zero, and the
    # two-call repair is charged as the two calls it admitted. The fourth case was never reserved,
    # because the spend ceiling had already been reached.
    assert [known for _, known in budget.settled] == [False, False, False]
    assert run.spent_micros == ceiling * 4
    assert run.admitted_calls == 4
    assert run.spent_micros >= 4 * ceiling
    for row in (timed_out, repaired, rate_limited):
        assert row.live_disposition == "measured"
        assert _note_facts(row.notes)["usage"] == "unknown"


def test_rows_state_the_effort_profile_support_and_usage_availability() -> None:
    """Every row states the policy, its support fact, how it is known and usage availability."""
    budget = _RecordingReservation()
    priced = Usage(input_tokens=5, output_tokens=2, cost=Decimal("0.000010"), unknown=False)
    gateway = _ScriptedLiveGateway(_scripted_gateway(_request()), reported_usage=priced)
    run = benchmark_inference.run_benchmark(
        _request(
            mode=Mode.LIVE,
            live_approved=True,
            max_calls=1,
            max_spend_micros=1_000_000,
            reasoning_effort="low",
            budget=budget,
        ),
        cases_root=CASES_ROOT,
        clock=ScriptedClock(),
        gateway=gateway,
    )

    measured = _note_facts(run.rows[0].notes)
    assert measured == {
        "reasoning": "low",
        "support": "supported",
        "probe": "probe_measured",
        "usage": "known",
    }
    assert run.rows[0].usage.spend_micros == 10
    assert budget.settled == [(run.rows[0].case_id, True)]
    # Every later row still states the policy and the profile, with no usage because no call ran.
    for row in run.rows[1:]:
        facts = _note_facts(row.notes)
        assert facts["reasoning"] == "low"
        assert facts["support"] == "supported"
        assert facts["usage"] == "unknown"
    # The default policy needs no member, so its profile states that no probe was required.
    default_gateway = _ScriptedLiveGateway(_scripted_gateway(_request()))
    default_run = benchmark_inference.run_benchmark(
        _request(
            mode=Mode.LIVE,
            live_approved=True,
            max_calls=1,
            max_spend_micros=1_000_000,
            budget=_RecordingReservation(),
        ),
        cases_root=CASES_ROOT,
        clock=ScriptedClock(),
        gateway=default_gateway,
    )
    facts = _note_facts(default_run.rows[0].notes)
    assert facts["reasoning"] == "default"
    assert facts["support"] == "supported"
    assert facts["probe"] == "not_required"


def test_a_scripted_low_run_stays_scripted_and_unmeasured(tmp_path: Path) -> None:
    """A scripted `low` run replays the reviewed cases, consults no ledger and claims no measure."""
    report = tmp_path / "scripted-low.json"
    status = dev_cli.main(
        [
            "benchmark-inference",
            "--scenario",
            "analysis",
            "--mode",
            "scripted",
            "--reasoning-effort",
            "low",
            "--report",
            str(report),
        ]
    )
    assert status == dev_cli.EXIT_OK
    rows = _document_rows(json.loads(report.read_text(encoding="utf-8")))
    assert len(rows) == len(_case_ids(Scenario.ANALYSIS))
    for row in rows:
        assert row["scripted"] is True
        assert row["live_disposition"] == "unmeasured"
        assert row["unmeasured_reason"] == "scripted_replay"
        assert set(row) == ROW_KEYS
        facts = _note_facts(cast("str", row["notes"]))
        assert facts["reasoning"] == "low"
        assert facts["support"] == "supported"
        # Nothing probed anything in a replay, so the row says so rather than borrowing a fact.
        assert facts["probe"] == "unmeasured"
        assert facts["usage"] == "unknown"
    # A scripted run never consults the reservation port and charges no spend.
    budget = _RecordingReservation()
    run = benchmark_inference.run_benchmark(
        _request(reasoning_effort="low", budget=budget),
        cases_root=CASES_ROOT,
        clock=ScriptedClock(),
        gateway=_scripted_gateway(_request()),
    )
    assert (budget.reserved, budget.settled) == ([], [])
    assert (run.spent_micros, run.admitted_calls) == (0, len(run.rows))
    assert {row.live_disposition for row in run.rows} == {"unmeasured"}


def _scripted_assessment() -> PromotionAssessment:
    """Score two scripted runs, so the comparison document has real rows behind it.

    Returns:
        The assessment of the buffered baseline against the diagnostic streaming arm. Both are
        replays and both are far below the sample floor, so the comparison is ineligible: the
        document is about disclosure, not about a gain.
    """
    baseline = _run(_request())
    diagnostic = _run(_request(variant=Variant.STREAMING, transport=Transport.DIAGNOSTIC))
    return assess_promotion(
        baseline.rows,
        diagnostic.rows,
        live=False,
        budget_evidence=False,
        cold=True,
    )


def test_the_comparison_document_is_closed_and_redacted() -> None:
    """The comparison document is sorted, closed, deterministic and carries no private text."""
    assessment = _scripted_assessment()
    document = comparison_document(assessment)

    assert set(document) == COMPARISON_KEYS
    assert list(document) == sorted(document)
    for arm_key in ("baseline", "variant"):
        arm = cast("Mapping[str, object]", document[arm_key])
        assert list(arm) == sorted(arm)
        assert set(arm) >= {"cold", "completion_rate", "counts", "spend_known", "transport"}
    paired = cast("Mapping[str, object]", document["paired"])
    assert list(paired) == sorted(paired)
    assert document["eligible"] is assessment.eligible
    assert document["compact_eligible"] is assessment.compact_eligible
    assert document["required_completed_samples"] == P95_MINIMUM_COMPLETED
    assert document["cost_cap_micros_per_completion"] is None
    reasons = cast("list[str]", document["reasons"])
    assert reasons == [reason.value for reason in assessment.reasons]
    assert set(reasons) <= {reason.value for reason in PromotionReason}
    # No replay promotes, whatever the scripted clock showed.
    assert document["eligible"] is False
    assert "scripted_only" in reasons

    text = json.dumps(document, sort_keys=True)
    for fragment in FORBIDDEN_DOCUMENT_FRAGMENTS:
        assert fragment not in text
    expectations = json.loads(
        (CASES_ROOT / "analysis-expectations.json").read_text(encoding="utf-8")
    )["expectations"]
    quoted = expectations[0]["acceptable_spans"][0]["text"]
    skill = expectations[0]["required_skills"][0]
    job_text = (EVALUATIONS_ROOT / "scenarios" / "backend-01" / "job.txt").read_text(
        encoding="utf-8"
    )
    assert quoted not in text
    assert skill not in text
    assert job_text.splitlines()[0] not in text

    # Two builds over the same rows serialise identically.
    assert json.dumps(comparison_document(_scripted_assessment())) == json.dumps(document)


def test_the_scripted_analysis_command_still_emits_its_rows_and_exit_code(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The scripted analysis command keeps its six rows, its summary line and its exit code."""
    report = tmp_path / "analysis.json"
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
    assert dev_cli.EXIT_OK == benchmark_inference.EXIT_OK == 0
    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert summary["rows"] == len(_case_ids(Scenario.ANALYSIS)) == 6
    assert summary["cases"] == 6
    assert summary["completed"] == 6
    assert summary["failed"] == 0
    assert summary["mode"] == "scripted"
    assert summary["variant"] == "baseline"
    assert summary["transport"] == "buffered"
    assert summary["scripted"] is True
    assert summary["unmeasured"] == 6
    assert summary["admitted_calls"] == 6
    assert summary["spent_micros"] == 0
    assert summary["p95_reasons"] == [SAMPLE_TOO_SMALL]

    document = json.loads(report.read_text(encoding="utf-8"))
    assert list(document) == ["document", "rows", "schema_version"]
    assert document["document"] == "roleward.inference-report"
    rows = _document_rows(document)
    assert [row["case_id"] for row in rows] == _case_ids(Scenario.ANALYSIS)
    assert {row["variant"] for row in rows} == {"baseline"}
    assert {row["transport"] for row in rows} == {"buffered"}
    assert {row["outcome"] for row in rows} == {"complete"}
    assert all(set(row) == ROW_KEYS for row in rows)
    # The command still emits one arm's rows: the scoring is a library surface above it.
    assert comparison_document(_scripted_assessment())["eligible"] is False
