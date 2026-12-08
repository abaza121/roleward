"""LIVE.03 invariants: the prompt-optimisation harness, its scorers, its budget and its output.

The harness runs entirely offline in this suite. The gateway is `ReplayGateway`, which answers from
the set's committed recorded responses and opens no socket; the ledger is `MemorySpendLedger`, which
keeps the same rows in process and touches no file; every instant comes from a fixed clock. So no
provider is contacted, no key is needed and no shared ledger is written, and two runs produce the
same report.

What these tests prove, and why each one matters:

* **Determinism.** The same case set and the same scripted responses produce the same report twice,
  byte for byte, because nothing in the harness reads a clock or a random source.
* **Scorers fail honestly.** Each of the six scorers passes the committed valid response and rejects
  one deliberately broken response for its own property: a malformed document, an unresolvable span,
  an over-capacity week, an unsupported citation, a wrong criterion count and a computed spend that
  is not the ledger delta.
* **The scorer path is blind to models.** Scoring a response calls no gateway method, and a run's
  gateway calls are exactly one `generate` per scored case, so no model judges a variant.
* **Budget arithmetic.** A variant's spend is the ledger's own delta, a pass that cannot fit refuses
  before any call and writes no report, and the optimization budget defaults to the owner's $5.00.
* **No content in output.** A scripted CLI run writes no case input and no response text to stdout,
  stderr or the report.
* **Promotion is recorded.** A promoted run carries the variant and the paragraph, a run that
  promotes nothing carries the reason, and a promotion outside the candidates is refused.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import logging
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Final, cast

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, Table, func, select

from roleward.adapters.llm.live import LiveFailureKind, LiveProviderError, MalformedCompletionShape
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import OPERATION_RUNS, SPEND_LEDGER
from roleward.api.settings import LlmMode, Settings
from roleward.dev import cli as dev_cli
from roleward.dev import optimize
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.ids import SpanId
from roleward.engine.contracts.live import PromptOptimizationReport, PromptVariant
from roleward.engine.contracts.notebook import SourcePackRef
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import SourceSpan
from roleward.engine.ports.model_gateway import (
    Capabilities,
    GenerationLimits,
    ModelGateway,
    ModelGatewayError,
    ModelResult,
    TutorStream,
)
from roleward.engine.runtime.errors import ProviderFailure
from roleward.engine.runtime.live_budget import BudgetRefusedFailure, CallCeiling, LiveBudgetGuard

#: Fixed instant every run's ledger rows carry, so a test proves no wall clock is read.
FIXED_CLOCK: Final[datetime] = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)

#: Owner scope the offline ledger double is read under.
SCOPE: Final[Scope] = Scope(owner_id=optimize.EVALUATION_OWNER, journey_id=None)

#: Conservative cost of one scripted case: an unknown row is charged its per-call ceiling.
PER_CALL_MICRO_USD: Final[int] = CallCeiling(
    context_tokens=optimize.EVALUATION_LIMITS.max_context_tokens,
    output_tokens=optimize.EVALUATION_LIMITS.max_output_tokens,
).per_call_micro_usd

#: The owner's optimization default in integer micro-USD: $5.00 (ADR-013 amendment, 2026-12-06).
OWNER_DEFAULT_MICRO_USD: Final[int] = 5_000_000


def _fixed_clock() -> datetime:
    """Return the fixed instant every ledger row is recorded at.

    Returns:
        The module's fixed aware UTC timestamp, so two runs cannot differ by a recorded instant.
    """
    return FIXED_CLOCK


def _case_set() -> optimize.CaseSet:
    """Load this checkout's labelled prompt-optimisation set.

    Returns:
        The loaded set with nine cases, two variants and the frozen corpus's stored spans.
    """
    return optimize.load_case_set()


def _no_promotion(
    reason: str = "No variant improves on the baseline in this pass.",
) -> optimize.PromotionDecision:
    """Build a decision that promotes nothing, with its recorded reason.

    Args:
        reason: The paragraph explaining why nothing was promoted.

    Returns:
        The decision the run records.
    """
    return optimize.PromotionDecision(promoted=None, decision=reason)


def _request(
    cases: optimize.CaseSet,
    *,
    decision: optimize.PromotionDecision | None = None,
    cap_micro_usd: int = OWNER_DEFAULT_MICRO_USD,
) -> optimize.OptimizationRequest:
    """Build the pass the tests run: the set's first variant against its other variant.

    Args:
        cases: Loaded labelled set.
        decision: Promotion decision to record, or `None` for "nothing promoted".
        cap_micro_usd: Cumulative spend ceiling of the pass.

    Returns:
        The request the harness scores.
    """
    return optimize.OptimizationRequest(
        cases=cases,
        baseline=cases.variants[0],
        candidates=tuple(
            variant for variant in cases.variants if variant.version != cases.variants[0].version
        ),
        decision=_no_promotion() if decision is None else decision,
        cap_micro_usd=cap_micro_usd,
    )


def _run(
    cases: optimize.CaseSet,
    *,
    request: optimize.OptimizationRequest | None = None,
    gateway_for: optimize.GatewayFactory | None = None,
) -> tuple[optimize.OptimizationRun, optimize.MemorySpendLedger]:
    """Run one offline pass with a fresh in-process ledger and the fixed clock.

    Args:
        cases: Loaded labelled set.
        request: The pass to run, or `None` for the default request.
        gateway_for: Gateway factory, or `None` for the set's replay gateway.

    Returns:
        The scored run and the ledger it recorded its spend in.
    """
    ledger = optimize.MemorySpendLedger()
    factory = _replay_factory(cases) if gateway_for is None else gateway_for
    run = optimize.run_optimization(
        request if request is not None else _request(cases),
        gateway_for=factory,
        ledger=ledger,
        scope=SCOPE,
        model=optimize.EVALUATION_MODEL,
        clock=_fixed_clock,
    )
    return run, ledger


def _replay_factory(cases: optimize.CaseSet) -> optimize.GatewayFactory:
    """Build the factory that answers every variant from the set's recorded responses.

    Args:
        cases: Loaded labelled set.

    Returns:
        A factory returning one replay gateway per variant. It ignores the guard because a replay
        never contacts a provider and therefore has no probe to record.
    """

    def factory(variant: PromptVariant, _guard: LiveBudgetGuard) -> ModelGateway:
        """Return the replay gateway pinned to one variant's prompt version.

        Args:
            variant: Variant whose version is recorded as the response's provenance.
            _guard: The pass's guard, unused by an offline replay.

        Returns:
            The deterministic replay gateway.
        """
        return optimize.ReplayGateway(cases, prompt_version=variant.version)

    return factory


def _report_bytes(run: optimize.OptimizationRun) -> bytes:
    """Render one report as the canonical bytes a report file holds.

    Args:
        run: The scored pass.

    Returns:
        Sorted-key, two-space-indented UTF-8 JSON with one trailing newline, so two runs can be
        compared byte for byte.
    """
    return (json.dumps(run.report.model_dump(mode="json"), indent=2, sort_keys=True) + "\n").encode(
        "utf-8"
    )


def _spans(cases: optimize.CaseSet, case: optimize.EvaluationCase) -> Mapping[SpanId, SourceSpan]:
    """Return the stored spans a case's citations resolve against.

    Args:
        cases: Loaded labelled set.
        case: Case being scored.

    Returns:
        The case's pinned pack spans, or an empty mapping for a case that pins no pack.
    """
    return {} if case.pack is None else cases.spans_for(case)


def _score(cases: optimize.CaseSet, label: str) -> optimize.ScoreResult:
    """Score one case's committed recorded response.

    Args:
        cases: Loaded labelled set.
        label: Case label to score.

    Returns:
        The case's score.
    """
    case = cases.case(label)
    return _score_payload(cases, label, cases.recording(case))


def _score_payload(
    cases: optimize.CaseSet, label: str, payload: object | None
) -> optimize.ScoreResult:
    """Score one supplied document, including `None` for a response the gateway refused.

    Args:
        cases: Loaded labelled set.
        label: Case label to score.
        payload: Decoded document to score, or `None`.

    Returns:
        The case's score.
    """
    case = cases.case(label)
    return optimize.score_case(case, payload, span_index=_spans(cases, case))


def _mutated(
    cases: optimize.CaseSet, label: str, mutate: Callable[[dict[str, object]], None]
) -> object:
    """Return one case's recording with a deliberate defect applied.

    Args:
        cases: Loaded labelled set.
        label: Case whose recording is mutated.
        mutate: Callable mutating the mutable copy in place.

    Returns:
        The mutated document.
    """
    document = cast("dict[str, object]", copy.deepcopy(cases.recording(cases.case(label))))
    mutate(document)
    return document


def _content_strings(cases: optimize.CaseSet) -> tuple[str, ...]:
    """Collect every long literal the harness must never print or report.

    Args:
        cases: Loaded labelled set.

    Returns:
        Each case's request document and every response string of at least 40 characters, so a
        capture can be proved to carry no case input and no response text.
    """
    strings: list[str] = [case.input for case in cases.cases]
    for case in cases.cases:
        strings.extend(_long_strings(cases.recording(case)))
    return tuple(strings)


def _long_strings(value: object) -> Iterator[str]:
    """Yield every long string inside one decoded JSON value.

    Args:
        value: Decoded JSON value to walk.

    Yields:
        Each string of at least 40 characters, at any depth.
    """
    if isinstance(value, str):
        if len(value) >= 40:
            yield value
        return
    if isinstance(value, dict):
        for item in cast("dict[str, object]", value).values():
            yield from _long_strings(item)
        return
    if isinstance(value, list):
        for item in cast("list[object]", value):
            yield from _long_strings(item)


class _SpyGateway:
    """Gateway double that records every port method a caller could invoke.

    Attributes:
        generate_calls: Generations answered.
        stream_calls: Streams requested.
        capability_calls: Capability records read.
    """

    def __init__(self, replay: optimize.ReplayGateway) -> None:
        """Bind the spy to the replay gateway it delegates to.

        Args:
            replay: The deterministic gateway whose answers are returned.
        """
        self._replay = replay
        self.generate_calls = 0
        self.stream_calls = 0
        self.capability_calls = 0

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Answer one generation and count the call.

        Args:
            task: Prompt task the case exercises.
            context: Request document the harness rendered.
            output_schema: Strict proposal model the response must satisfy.
            limits: Generation budget.

        Returns:
            The replay gateway's validated result.
        """
        self.generate_calls += 1
        return self._replay.generate(task, context, output_schema, limits)

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Count a stream request and refuse it.

        Args:
            task: Task slug the caller asked for.
            context: Prompt-ready request context.
            limits: Generation budget.

        Raises:
            NotImplementedError: Always, because the harness never streams.
        """
        self.stream_calls += 1
        raise NotImplementedError("the harness never streams")

    def capabilities(self) -> Capabilities:
        """Count a capability read and return the replay gateway's record.

        Returns:
            The replay backend's declared capability record.
        """
        self.capability_calls += 1
        return self._replay.capabilities()


class _RefusingGateway:
    """Gateway double that refuses every generation as invalid model output.

    It stands in for a provider whose response failed validation after the call, which the harness
    must record as a possibly billed unknown completion rather than as a free one (T30).
    """

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Refuse the response with the gateway's closed invalid-output failure.

        Args:
            task: Prompt task the case exercises.
            context: Request document the harness rendered.
            output_schema: Strict proposal model the response would have to satisfy.
            limits: Generation budget.

        Raises:
            ModelGatewayError: Always, with `INVALID_MODEL_OUTPUT`.
        """
        raise ModelGatewayError(
            ErrorCode.INVALID_MODEL_OUTPUT,
            "the synthetic provider response did not satisfy the task contract",
            details={
                "task": task,
                "prompt_version": "v1",
                "output_schema": output_schema.__name__,
                "attempts": 1,
                "failure_kind": "schema",
            },
        )

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse a stream request, which the harness never makes.

        Args:
            task: Task slug the caller asked for.
            context: Prompt-ready request context.
            limits: Generation budget.

        Raises:
            NotImplementedError: Always.
        """
        raise NotImplementedError("the harness never streams")

    def capabilities(self) -> Capabilities:
        """Return the same declared record the replay backend reports.

        Returns:
            A capability record that was never measured against a provider.
        """
        return Capabilities(
            provider="synthetic-refusal",
            model="synthetic-refusal",
            supports_streaming=False,
            supports_native_json_schema=False,
            supports_json_mode=False,
            supports_tool_calls=False,
            reports_token_usage=False,
            context_window_tokens=None,
            max_output_tokens=None,
            probed=False,
        )


class _ProviderFailingGateway:
    """Gateway double that fails one task's first generation, then delegates to the replay.

    A live provider failure happens before any document exists, which is a different condition from
    a response that failed its contract. The harness must count it as a failed case, charge the
    possibly billed call as unknown and keep scoring, so one bad response cannot abort a comparison
    the ledger already paid for.
    """

    def __init__(self, replay: ModelGateway, *, task: str, error: ProviderFailure) -> None:
        """Bind the double to the replay answers, the failing task and the typed failure.

        Args:
            replay: Deterministic gateway the remaining cases are answered from.
            task: Task slug whose first generation fails.
            error: Typed provider failure the failing generation raises.
        """
        self._replay = replay
        self._task = task
        self._error = error
        self._failed = False

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Fail the first generation of the failing task, then answer like the replay gateway.

        Args:
            task: Prompt task the case exercises.
            context: Request document the harness rendered.
            output_schema: Strict proposal model the response would have to satisfy.
            limits: Generation budget.

        Returns:
            The replay gateway's validated result for every case after the one failure.

        Raises:
            ProviderFailure: The bound typed failure, once, on the failing task's first call.
        """
        if task == self._task and not self._failed:
            self._failed = True
            raise self._error
        return self._replay.generate(task, context, output_schema, limits)

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse a stream request, which the harness never makes.

        Args:
            task: Task slug the caller asked for.
            context: Prompt-ready request context.
            limits: Generation budget.

        Raises:
            NotImplementedError: Always.
        """
        raise NotImplementedError("the harness never streams")

    def capabilities(self) -> Capabilities:
        """Return the replay backend's declared capability record.

        Returns:
            The record the replay gateway reports, which was never measured against a provider.
        """
        return self._replay.capabilities()


# ---------------------------------------------------------------------------------------------
# The labelled set: structure, provenance and the owner's six properties.
# ---------------------------------------------------------------------------------------------


def test_the_labelled_set_covers_every_task_and_every_scorer() -> None:
    """Nine held-back cases cover all four tasks and all six properties at least once."""
    cases = _case_set()
    assert cases.set_version == 1
    assert cases.corpus_id == "i2-i4"
    assert len(cases.cases) == 9
    tasks = {case.task for case in cases.cases}
    assert tasks == {
        optimize.CaseTask.PLANNER,
        optimize.CaseTask.LESSON_MATERIALISER,
        optimize.CaseTask.TUTOR,
        optimize.CaseTask.ASSESSOR,
    }
    # Two cases per task, three for the lesson materialiser, so every task has a held-back case.
    for task in tasks:
        assert len([case for case in cases.cases if case.task is task]) >= 2
    case_scorers = {case.scorer for case in cases.cases}
    assert case_scorers == {
        scorer for scorer in optimize.Scorer if scorer is not optimize.Scorer.BUDGET_HONESTY
    }


def test_every_case_label_and_variant_is_declared_once() -> None:
    """A label identifies one case and a version identifies one variant."""
    cases = _case_set()
    labels = [case.case for case in cases.cases]
    assert len(set(labels)) == len(labels)
    versions = [variant.version for variant in cases.variants]
    assert len(set(versions)) == len(versions)
    assert [variant.label for variant in cases.variants] == ["baseline-v1", "candidate-v2"]


def test_a_case_is_data_and_refuses_a_variant_level_property() -> None:
    """A case cannot claim the per-variant budget check, and a citation case needs its pack."""
    with pytest.raises(ValueError):
        optimize.EvaluationCase(
            case="budget-honesty",
            task=optimize.CaseTask.TUTOR,
            scorer=optimize.Scorer.BUDGET_HONESTY,
            input="synthetic request",
        )
    with pytest.raises(ValueError):
        optimize.EvaluationCase(
            case="lesson-without-pack",
            task=optimize.CaseTask.LESSON_MATERIALISER,
            scorer=optimize.Scorer.REFERENCE_EXACTNESS,
            input="synthetic request",
        )
    with pytest.raises(ValueError):
        optimize.EvaluationCase(
            case="planner-without-capacity",
            task=optimize.CaseTask.PLANNER,
            scorer=optimize.Scorer.SCHEDULE_FEASIBILITY,
            input="synthetic request",
        )
    with pytest.raises(ValueError):
        optimize.EvaluationCase(
            case="assessor-without-criteria",
            task=optimize.CaseTask.ASSESSOR,
            scorer=optimize.Scorer.CRITERION_COVERAGE,
            input="synthetic request",
        )


def test_a_pack_pinned_case_is_resolved_against_the_frozen_corpus() -> None:
    """Every pinned pack resolves to stored spans of the frozen i2-i4 corpus."""
    cases = _case_set()
    pinned = [case for case in cases.cases if case.pack is not None]
    assert len(pinned) >= 3
    for case in pinned:
        spans = cases.spans_for(case)
        assert spans, f"case {case.case} pins a pack with no stored passage"
        # The request renders at least one stored passage of the pinned pack: a citation can only
        # name a passage the request showed, and a citation case must cite one.
        rendered = [
            span
            for span in spans.values()
            if span.snapshot_id in case.input
            and json.dumps(span.excerpt, ensure_ascii=False) in case.input
        ]
        assert rendered, f"case {case.case} renders no stored passage of its pinned pack"
        assert _score(cases, case.case).passed
    # A pack the corpus does not hold is refused rather than resolved to another pack.
    with pytest.raises(optimize.EvaluationSetError):
        cases.spans_for(
            optimize.EvaluationCase(
                case="unknown-pack",
                task=optimize.CaseTask.TUTOR,
                scorer=optimize.Scorer.CITATION_SUPPORT,
                input="synthetic request",
                pack=SourcePackRef(pack_id="pack:0190f3a0-0000-7000-8000-0000000009ff", version=1),
            )
        )


def test_the_set_refuses_an_unknown_variant_or_recording() -> None:
    """A label the set does not hold is refused instead of guessed."""
    cases = _case_set()
    with pytest.raises(optimize.EvaluationSetError):
        cases.variant("candidate-v9")
    damaged = dataclasses.replace(cases, recordings={})
    with pytest.raises(optimize.EvaluationSetError):
        damaged.recording(cases.case("planner-schema"))
    damaged_packs = dataclasses.replace(cases, packs={})
    with pytest.raises(optimize.EvaluationSetError):
        damaged_packs.spans_for(cases.case("lesson-references"))


# ---------------------------------------------------------------------------------------------
# Determinism and the scorer path.
# ---------------------------------------------------------------------------------------------


def test_the_same_case_set_and_responses_produce_the_same_report_twice() -> None:
    """Two runs of the same inputs write byte-identical reports, with no clock or randomness."""
    cases = _case_set()
    first, first_ledger = _run(cases)
    second, second_ledger = _run(cases)
    assert _report_bytes(first) == _report_bytes(second)
    assert [outcome.result for outcome in first.outcomes] == [
        outcome.result for outcome in second.outcomes
    ]
    # The same figures, and the same recorded instants, prove neither run read the wall clock.
    assert first_ledger.records == second_ledger.records


def test_the_scorer_path_calls_no_gateway_method() -> None:
    """Scoring reads the case and the document only, so no model can judge a variant."""
    cases = _case_set()
    spy = _SpyGateway(optimize.ReplayGateway(cases, prompt_version="v1"))
    for case in cases.cases:
        score = optimize.score_case(case, cases.recording(case), span_index=_spans(cases, case))
        assert score.passed, f"the committed response of {case.case} did not pass"
    assert spy.generate_calls == 0
    assert spy.stream_calls == 0
    assert spy.capability_calls == 0


def test_a_run_makes_exactly_one_generation_per_case_and_variant() -> None:
    """A run's gateway traffic is one generation per case per variant, and nothing else."""
    cases = _case_set()
    spy = _SpyGateway(optimize.ReplayGateway(cases, prompt_version="v1"))
    run, _ = _run(cases, gateway_for=lambda _variant, _guard: spy)
    assert spy.generate_calls == len(cases.cases) * len(run.outcomes)
    assert spy.stream_calls == 0
    assert spy.capability_calls == 0


# ---------------------------------------------------------------------------------------------
# The six scorers: the committed valid response passes, a broken one fails for its own property.
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "label",
    [
        "planner-schedule",
        "planner-schema",
        "lesson-schema",
        "lesson-references",
        "lesson-citations",
        "tutor-schema",
        "tutor-citations",
        "assessor-schema",
        "assessor-criteria",
    ],
)
def test_each_case_passes_its_committed_valid_response(label: str) -> None:
    """The held-back committed response passes the property its case names."""
    result = _score(_case_set(), label)
    assert result.passed
    assert result.reason is optimize.ScoreReason.PASSED


def test_schema_validity_rejects_a_malformed_document() -> None:
    """A document that is not the task's contract fails as schema-invalid."""
    cases = _case_set()

    def without_objectives(document: dict[str, object]) -> None:
        document.pop("objectives")

    def wrong_type(document: dict[str, object]) -> None:
        activities = cast("list[dict[str, object]]", document["activities"])
        activities[0]["minutes"] = "forty"

    def unknown_field(document: dict[str, object]) -> None:
        document["unexpected"] = "value"

    without = _mutated(cases, "planner-schema", without_objectives)
    mistyped = _mutated(cases, "planner-schema", wrong_type)
    unknown = _mutated(cases, "planner-schema", unknown_field)
    for document in (without, mistyped, unknown, ["not", "an", "object"], None):
        score = _score_payload(cases, "planner-schema", document)
        assert not score.passed
        assert score.reason is optimize.ScoreReason.SCHEMA_INVALID


def test_reference_exactness_rejects_an_unresolvable_span() -> None:
    """A citation to a passage the pinned pack does not store is unresolvable."""
    cases = _case_set()

    def unknown_span(document: dict[str, object]) -> None:
        citations = cast("list[dict[str, object]]", document["citations"])
        citations[0]["span_id"] = "span:0190f3a0-0000-7000-8000-0000000009ff"

    def wrong_snapshot(document: dict[str, object]) -> None:
        citations = cast("list[dict[str, object]]", document["citations"])
        citations[0]["snapshot_id"] = "source:0190f3a0-0000-7000-8000-0000000009ff"

    def restated_locator(document: dict[str, object]) -> None:
        citations = cast("list[dict[str, object]]", document["citations"])
        citations[0]["display_locator"] = "IDM-02 section 3, Guidance"

    def empty_claim(document: dict[str, object]) -> None:
        citations = cast("list[dict[str, object]]", document["citations"])
        citations[0]["claim_end"] = citations[0]["claim_start"]

    for mutate in (unknown_span, wrong_snapshot, restated_locator, empty_claim):
        score = _score_payload(
            cases, "lesson-references", _mutated(cases, "lesson-references", mutate)
        )
        assert not score.passed
        assert score.reason is optimize.ScoreReason.REFERENCE_UNRESOLVED


def test_citation_support_rejects_an_unsupported_citation() -> None:
    """A lesson citation the runtime did not validate, and a tutor claim it cannot resolve, fail."""
    cases = _case_set()

    def unsupported(document: dict[str, object]) -> None:
        citations = cast("list[dict[str, object]]", document["citations"])
        citations[0]["validation"] = "unsupported"

    def unresolved_claim(document: dict[str, object]) -> None:
        claims = cast("list[dict[str, object]]", document["claim_citations"])
        claims[0]["span_id"] = "span:0190f3a0-0000-7000-8000-0000000009ff"

    for label, mutate in (("lesson-citations", unsupported), ("tutor-citations", unresolved_claim)):
        score = _score_payload(cases, label, _mutated(cases, label, mutate))
        assert not score.passed
        assert score.reason is optimize.ScoreReason.CITATION_UNSUPPORTED


def test_schedule_feasibility_rejects_an_over_capacity_week() -> None:
    """An activity larger than any week's capacity cannot be placed, so the plan is infeasible."""
    cases = _case_set()

    def oversized(document: dict[str, object]) -> None:
        activities = cast("list[dict[str, object]]", document["activities"])
        activities[0]["minutes"] = 400

    score = _score_payload(
        cases, "planner-schedule", _mutated(cases, "planner-schedule", oversized)
    )
    assert not score.passed
    assert score.reason is optimize.ScoreReason.SCHEDULE_INFEASIBLE


def test_criterion_coverage_rejects_a_wrong_criterion_count() -> None:
    """An extra, a missing and a duplicated criterion result each fail coverage."""
    cases = _case_set()
    case = cases.case("assessor-criteria")
    frozen = list(case.criteria or ())

    def extra(document: dict[str, object]) -> None:
        results = cast("list[dict[str, object]]", document["criterion_results"])
        results.append(dict(results[0], criterion_id="rubric:not-a-frozen-criterion"))

    def missing(document: dict[str, object]) -> None:
        results = cast("list[dict[str, object]]", document["criterion_results"])
        results.pop()

    def duplicated(document: dict[str, object]) -> None:
        results = cast("list[dict[str, object]]", document["criterion_results"])
        results[1]["criterion_id"] = results[0]["criterion_id"]

    for mutate in (extra, missing, duplicated):
        score = _score_payload(
            cases, "assessor-criteria", _mutated(cases, "assessor-criteria", mutate)
        )
        assert not score.passed
        assert score.reason is optimize.ScoreReason.CRITERION_MISMATCH
    # The frozen list itself is what the response is counted against.
    assert len(frozen) == 2


def test_budget_honesty_rejects_a_computed_zero() -> None:
    """A reported spend that is not the ledger delta fails, and the delta passes."""
    computed = optimize.score_budget_honesty(
        label="candidate-v2",
        recorded_micro_usd=0,
        ledger_before_micro_usd=0,
        ledger_after_micro_usd=PER_CALL_MICRO_USD,
    )
    assert not computed.passed
    assert computed.reason is optimize.ScoreReason.SPEND_MISMATCH
    honest = optimize.score_budget_honesty(
        label="candidate-v2",
        recorded_micro_usd=PER_CALL_MICRO_USD,
        ledger_before_micro_usd=0,
        ledger_after_micro_usd=PER_CALL_MICRO_USD,
    )
    assert honest.passed
    # A credit is not a spend either.
    credit = optimize.score_budget_honesty(
        label="candidate-v2",
        recorded_micro_usd=-PER_CALL_MICRO_USD,
        ledger_before_micro_usd=PER_CALL_MICRO_USD,
        ledger_after_micro_usd=0,
    )
    assert not credit.passed


# ---------------------------------------------------------------------------------------------
# Budget arithmetic: the ledger delta, the refusal, and the owner's $5.00 default.
# ---------------------------------------------------------------------------------------------


def test_a_variant_spends_exactly_the_ledger_delta() -> None:
    """Each variant's reported spend is the ledger's own accounting delta, never an estimate."""
    cases = _case_set()
    run, ledger = _run(cases)
    totals = ledger.totals(SCOPE)
    assert totals.records == len(cases.cases) * len(run.outcomes)
    assert totals.unknown_calls == totals.records
    expected_per_variant = PER_CALL_MICRO_USD * len(cases.cases)
    assert [outcome.result.spend_micro_usd for outcome in run.outcomes] == [
        expected_per_variant,
        expected_per_variant,
    ]
    # The report's total is the sum of the deltas and never exceeds the ledger's accounting spend.
    spent = sum(outcome.result.spend_micro_usd for outcome in run.outcomes)
    assert run.report.budget.spent_micro_usd == spent
    assert run.report.budget.remaining_micro_usd == run.report.budget.cap_micro_usd - spent
    assert all(score.passed for outcome in run.outcomes for score in outcome.scores)


def test_a_pass_whose_envelope_exceeds_the_budget_refuses_before_any_call() -> None:
    """A pass that cannot fit its admitted amount makes no call and records no spend row."""
    cases = _case_set()
    request = _request(cases, cap_micro_usd=13_319)
    ledger = optimize.MemorySpendLedger()
    with pytest.raises(BudgetRefusedFailure) as refused:
        optimize.run_optimization(
            request,
            gateway_for=lambda variant, _guard: optimize.ReplayGateway(
                cases, prompt_version=variant.version
            ),
            ledger=ledger,
            scope=SCOPE,
            model=optimize.EVALUATION_MODEL,
            clock=_fixed_clock,
        )
    assert refused.value.code is ErrorCode.BUDGET_EXCEEDED
    assert ledger.records == ()


def test_a_refused_pass_writes_no_report_file(tmp_path: Path) -> None:
    """The command refuses with BUDGET_EXCEEDED before scoring and leaves no report behind."""
    report = tmp_path / "prompt-optimization.json"
    status = dev_cli.main(
        [
            "optimize-prompts",
            "--budget-usd",
            "0.001",
            "--report",
            str(report),
            "--decision",
            "Nothing is promoted: the pass could not fit its budget.",
        ]
    )
    assert status == dev_cli.EXIT_LIVE_UNSUCCESSFUL
    assert not report.exists()


def test_the_optimization_budget_defaults_to_five_usd(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without --budget-usd the pass is admitted the owner's $5.00, in integer micro-USD."""
    report = tmp_path / "prompt-optimization.json"
    status = dev_cli.main(
        [
            "optimize-prompts",
            "--report",
            str(report),
            "--decision",
            "Nothing is promoted: the scripted pass replays one recording per case.",
        ]
    )
    assert status == 0
    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert summary["budget"]["admitted_micro_usd"] == OWNER_DEFAULT_MICRO_USD
    written = PromptOptimizationReport.model_validate_json(report.read_bytes())
    assert written.budget.cap_micro_usd == OWNER_DEFAULT_MICRO_USD
    assert optimize.OPTIMIZATION_BUDGET_DEFAULT_USD == Decimal("5.00")


def test_an_explicit_budget_lowers_the_admitted_amount(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """--budget-usd 2 admits exactly $2.00 and never the owner's default."""
    report = tmp_path / "prompt-optimization.json"
    status = dev_cli.main(
        [
            "optimize-prompts",
            "--budget-usd",
            "2",
            "--report",
            str(report),
            "--decision",
            "Nothing is promoted: the scripted pass replays one recording per case.",
        ]
    )
    assert status == 0
    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert summary["budget"]["admitted_micro_usd"] == 2_000_000
    written = PromptOptimizationReport.model_validate_json(report.read_bytes())
    assert written.budget.cap_micro_usd == 2_000_000


def test_an_explicit_budget_above_the_ledger_balance_refuses(
    migrated_db_path: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A $31 argument against a $30 ledger refuses with BUDGET_EXCEEDED and writes no report."""
    report = tmp_path / "prompt-optimization.json"
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        llm_mode=LlmMode.LIVE,
        llm_base_url="https://example.invalid/api/v1",
        llm_api_key=SecretStr("synthetic-not-a-credential"),
        llm_model="synthetic-live-model",
        db_path=migrated_db_path,
    )
    with caplog.at_level(logging.INFO, logger=dev_cli.DEV_LOGGER):
        with pytest.MonkeyPatch.context() as patcher:
            patcher.setattr(dev_cli, "load_settings", lambda: settings)
            status = dev_cli.main(
                [
                    "optimize-prompts",
                    "--live",
                    "--budget-usd",
                    "31",
                    "--db",
                    str(migrated_db_path),
                    "--report",
                    str(report),
                    "--decision",
                    "Nothing is promoted: the pass was refused before any call.",
                ]
            )
    assert status == dev_cli.EXIT_LIVE_UNSUCCESSFUL
    assert not report.exists()
    assert any(ErrorCode.BUDGET_EXCEEDED.value in record.getMessage() for record in caplog.records)
    # The refusal happened before the reservation, so it wrote no run row and no spend row.
    engine = create_sqlite_engine(migrated_db_path)
    try:
        assert _row_count(engine, OPERATION_RUNS) == 0
        assert _row_count(engine, SPEND_LEDGER) == 0
    finally:
        engine.dispose()


def test_the_live_command_refuses_without_a_credential(
    migrated_db_path: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A live run with no configured credential refuses instead of starting."""
    report = tmp_path / "prompt-optimization.json"
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        llm_mode=LlmMode.LIVE,
        llm_base_url="https://example.invalid/api/v1",
        llm_api_key=SecretStr(""),
        llm_model="synthetic-live-model",
        db_path=migrated_db_path,
    )
    with caplog.at_level(logging.INFO, logger=dev_cli.DEV_LOGGER):
        with pytest.MonkeyPatch.context() as patcher:
            patcher.setattr(dev_cli, "load_settings", lambda: settings)
            status = dev_cli.main(
                [
                    "optimize-prompts",
                    "--live",
                    "--db",
                    str(migrated_db_path),
                    "--report",
                    str(report),
                    "--decision",
                    "Nothing is promoted: the live run refused to start.",
                ]
            )
    assert status == dev_cli.EXIT_LIVE_UNSUCCESSFUL
    assert not report.exists()
    assert any("no_credential" in record.getMessage() for record in caplog.records)


def _row_count(engine: Engine, table: Table) -> int:
    """Count the rows one ledger table holds.

    Args:
        engine: Migrated SQLite engine.
        table: SQLAlchemy table to count.

    Returns:
        The row count, so a refusal can be proved to have written nothing.
    """
    with engine.connect() as connection:
        value = connection.execute(select(func.count()).select_from(table)).scalar_one()
    return int(value)


def test_money_is_converted_once_and_never_a_float() -> None:
    """Dollar text converts to exact integer micro-USD and a fraction is refused."""
    assert optimize.micro_usd_from_usd(Decimal("5")) == OWNER_DEFAULT_MICRO_USD
    assert optimize.micro_usd_from_usd(Decimal("0.000001")) == 1
    with pytest.raises(ValueError):
        optimize.micro_usd_from_usd(Decimal("0.0000001"))
    with pytest.raises(ValueError):
        optimize.micro_usd_from_usd(Decimal("0"))
    with pytest.raises(ValueError):
        optimize.micro_usd_from_usd(Decimal("-1"))


def test_the_admitted_amount_is_the_lower_of_the_request_and_the_balance() -> None:
    """An explicit amount above the balance refuses while the default is merely lowered."""
    with pytest.raises(BudgetRefusedFailure) as refused:
        optimize.admitted_budget_micro_usd(
            requested_micro_usd=31_000_000,
            remaining_micro_usd=29_999_567,
            explicit=True,
        )
    assert refused.value.code is ErrorCode.BUDGET_EXCEEDED
    assert (
        optimize.admitted_budget_micro_usd(
            requested_micro_usd=OWNER_DEFAULT_MICRO_USD,
            remaining_micro_usd=2_000_000,
            explicit=False,
        )
        == 2_000_000
    )
    assert (
        optimize.admitted_budget_micro_usd(
            requested_micro_usd=2_000_000,
            remaining_micro_usd=None,
            explicit=True,
        )
        == 2_000_000
    )


def test_a_gateway_refusal_is_a_failed_case_with_an_unknown_charge() -> None:
    """A possibly billed call records an unknown row and fails the case as schema-invalid."""
    cases = _case_set()
    run, ledger = _run(cases, gateway_for=lambda _variant, _guard: _RefusingGateway())
    assert len(ledger.records) == len(cases.cases) * len(run.outcomes)
    assert {record.basis.value for record in ledger.records} == {"unknown"}
    assert all(outcome.result.passed == 0 for outcome in run.outcomes)
    assert all(
        score.reason is optimize.ScoreReason.SCHEMA_INVALID
        for outcome in run.outcomes
        for score in outcome.scores
        if score.scorer is not optimize.Scorer.BUDGET_HONESTY
    )


# ---------------------------------------------------------------------------------------------
# No secrets or content in output; the report is the contract model.
# ---------------------------------------------------------------------------------------------


def test_a_live_provider_failure_is_a_failed_case_with_an_unknown_charge(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A refused live completion fails its case, logs structure only and the pass still compares."""
    cases = _case_set()
    shape = MalformedCompletionShape(
        body_bytes=182,
        body_is_json=True,
        top_level_keys=("choices", "id", "model", "object", "usage"),
        top_level_key_count=5,
        choices_length=1,
        choice_keys=("finish_reason", "index", "message"),
        choice_key_count=3,
        message_keys=("content", "role"),
        message_key_count=2,
        content_python_type="NoneType",
        content_types=(),
        content_length=None,
        content_part_count=None,
        content_item_keys=(),
        content_item_key_count=0,
        finish_reason="length",
    )
    error = LiveProviderError(
        ErrorCode.PROVIDER_UNAVAILABLE,
        "the synthetic provider returned a refused completion",
        kind=LiveFailureKind.MALFORMED_RESPONSE,
        status=200,
        malformed_shape=shape,
    )
    context_marker = "SYNTHETIC CASE CONTEXT THAT MUST NOT BE LOGGED"

    def factory(variant: PromptVariant, _guard: LiveBudgetGuard) -> ModelGateway:
        """Return one failing gateway per variant, replaying every case after the failure.

        Args:
            variant: Variant whose version the replay records.
            _guard: The pass's guard, unused by the double.

        Returns:
            The gateway double.
        """
        return _ProviderFailingGateway(
            optimize.ReplayGateway(cases, prompt_version=variant.version),
            task=optimize.CaseTask.PLANNER.value,
            error=error,
        )

    with caplog.at_level(logging.WARNING, logger="roleward.dev.optimize"):
        run, ledger = _run(cases, gateway_for=factory)

    assert len(run.outcomes) == 2
    for outcome in run.outcomes:
        failed = [
            score
            for score in outcome.scores
            if score.reason is optimize.ScoreReason.PROVIDER_FAILURE
        ]
        # The first planner case is the one the double fails; the other eight still score.
        assert len(failed) == 1
        assert failed[0].scorer is optimize.Scorer.SCHEDULE_FEASIBILITY
        assert failed[0].label == "planner-schedule"
        assert failed[0].passed is False
        assert outcome.result.cases == 9
        assert outcome.result.passed == 8
    assert len(ledger.records) == len(cases.cases) * len(run.outcomes)
    assert {record.basis.value for record in ledger.records} == {"unknown"}
    diagnostics = [
        record.getMessage()
        for record in caplog.records
        if "prompt_optimization.provider_failure" in record.getMessage()
    ]
    assert len(diagnostics) == 2
    for message in diagnostics:
        assert "case=planner-schedule" in message
        assert "code=PROVIDER_UNAVAILABLE" in message
        assert "kind=malformed_response" in message
        assert "status=200" in message
        assert "content_type=NoneType" in message
        assert "finish_reason=length" in message
        assert context_marker not in message


def test_a_provider_failure_without_a_shape_logs_its_closed_code_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A provider failure that is not a malformed live body logs no body fields and no text."""
    cases = _case_set()
    error = ProviderFailure(ErrorCode.PROVIDER_UNAVAILABLE, "the synthetic provider is unavailable")

    def factory(variant: PromptVariant, _guard: LiveBudgetGuard) -> ModelGateway:
        """Return one generic provider-failing gateway per variant.

        Args:
            variant: Variant whose version the replay records.
            _guard: The pass's guard, unused by the double.

        Returns:
            The gateway double.
        """
        return _ProviderFailingGateway(
            optimize.ReplayGateway(cases, prompt_version=variant.version),
            task=optimize.CaseTask.PLANNER.value,
            error=error,
        )

    with caplog.at_level(logging.WARNING, logger="roleward.dev.optimize"):
        run, _ledger = _run(cases, gateway_for=factory)

    assert all(outcome.result.passed == 8 for outcome in run.outcomes)
    diagnostics = [
        record.getMessage()
        for record in caplog.records
        if "prompt_optimization.provider_failure" in record.getMessage()
    ]
    assert len(diagnostics) == 2
    assert all("code=PROVIDER_UNAVAILABLE" in message for message in diagnostics)
    assert all("body_bytes" not in message for message in diagnostics)
    assert all("kind=" not in message for message in diagnostics)


def test_a_scripted_run_reports_no_case_input_and_no_response_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """stdout, stderr and the report carry neither a case's request nor a recorded response."""
    cases = _case_set()
    report = tmp_path / "prompt-optimization.json"
    status = dev_cli.main(
        [
            "optimize-prompts",
            "--report",
            str(report),
            "--decision",
            "Nothing is promoted: the scripted pass replays one recording per case.",
        ]
    )
    assert status == 0
    captured = capsys.readouterr()
    output = captured.out + captured.err + report.read_text(encoding="utf-8")
    for text in _content_strings(cases):
        assert text not in output
    assert "api_key" not in output
    assert "synthetic-not-a-credential" not in output


def test_the_cli_writes_the_report_through_the_contract_model(tmp_path: Path) -> None:
    """The written report is exactly the contract model, with integer case counts and money."""
    report = tmp_path / "prompt-optimization.json"
    status = dev_cli.main(
        [
            "optimize-prompts",
            "--report",
            str(report),
            "--decision",
            "Nothing is promoted: the scripted pass replays one recording per case.",
        ]
    )
    assert status == 0
    written = PromptOptimizationReport.model_validate_json(report.read_bytes())
    assert written.baseline.cases == 9
    assert written.baseline.passed == 9
    assert written.candidates[0].cases == 9
    assert written.candidates[0].passed == 9
    assert written.promoted is None
    assert written.decision.startswith("Nothing is promoted")
    assert isinstance(written.budget.spent_micro_usd, int)
    assert report.read_text(encoding="utf-8").endswith("\n")


# ---------------------------------------------------------------------------------------------
# Promotion is a recorded decision.
# ---------------------------------------------------------------------------------------------


def test_a_run_that_promotes_records_the_variant_and_the_reason() -> None:
    """A promotion is the operator's recorded decision, copied into the report unchanged."""
    cases = _case_set()
    candidate = cases.variant("candidate-v2")
    reason = "The candidate passed every labelled case at the same cost, so it is promoted."
    run, _ = _run(
        cases,
        request=_request(
            cases,
            decision=optimize.PromotionDecision(promoted=candidate, decision=reason),
        ),
    )
    assert run.report.promoted is not None
    assert run.report.promoted.version == candidate.version
    assert run.report.decision == reason


def test_a_run_that_promotes_nothing_records_the_reason() -> None:
    """Nothing promoted is still a recorded decision with its paragraph."""
    cases = _case_set()
    reason = "No variant improves on the baseline, so no prompt version is published."
    run, _ = _run(
        cases,
        request=_request(
            cases, decision=optimize.PromotionDecision(promoted=None, decision=reason)
        ),
    )
    assert run.report.promoted is None
    assert run.report.decision == reason


def test_a_promotion_outside_the_candidates_is_refused() -> None:
    """Promoting the baseline or an unevaluated variant is refused before any call."""
    cases = _case_set()
    baseline = cases.variants[0]
    with pytest.raises(ValueError):
        _request(
            cases,
            decision=optimize.PromotionDecision(
                promoted=baseline, decision="The baseline is promoted as a no-op."
            ),
        )
    with pytest.raises(ValueError):
        _request(
            cases,
            decision=optimize.PromotionDecision(
                promoted=PromptVariant(
                    version="v9", label="unmeasured", description="Never evaluated by this pass."
                ),
                decision="The unmeasured variant is promoted.",
            ),
        )
