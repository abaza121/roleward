"""Adapter tests for the bounded extraction runner: strict payload, spans, repair, limits, runs.

The runner is the seam the analyst operations share (I1.08): it sends one pinned request through the
`ModelGateway` port, verifies every span a proposal claims against the exact pinned text, enforces
the Engine Spec section 4.4 ceilings and records one run, whichever way the attempt ends. These
tests prove the four boundaries that make that seam safe:

* **Strict payload and span integrity.** An unknown field, a foreign snapshot identifier, a
  fabricated offset range and a re-typed excerpt are all refused, and a refusal stores no analysis.
* **Bounded repair and retry.** One eligible repair can succeed; a second invalid response ends the
  attempt; a response the gateway already repaired cannot spend a second repair; a transient
  transport failure is retried at most twice, while an authorisation failure is never retried.
* **Limits.** A request above a documented ceiling or beyond the model's reported window is refused
  before any call, and the window refusal is recoverable rather than a silent truncation.
* **Provenance and honest usage.** The run row carries the model, prompt, schema, policy, input
  versions, repair count and reported usage; missing usage stays unknown; and no write is open while
  a model call runs.

Every fixture here is synthetic: the response documents quote a made-up job advertisement, and the
scripted gateway answers from a throwaway prompt tree under `tmp_path`, so no job or CV content is
committed and no provider is called. The suite's autouse network guard stays in force.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Final

import pytest

from roleward.adapters.llm.capabilities import SCRIPTED_CAPABILITIES
from roleward.adapters.llm.scripted import PROMPT_VERSION_PATTERN as SCRIPTED_PROMPT_PATTERN
from roleward.adapters.llm.scripted import TASK_PATTERN as SCRIPTED_TASK_PATTERN
from roleward.adapters.llm.scripted import ScriptedGateway
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.model_gateway import (
    MAX_ANALYSIS_CALLS,
    MAX_EXTRACTION_CONTEXT_TOKENS,
    MAX_EXTRACTION_OUTPUT_TOKENS,
    MAX_SCHEMA_REPAIRS,
    MAX_TRANSIENT_RETRIES,
    PROMPT_VERSION_PATTERN,
    TASK_SLUG_PATTERN,
    Capabilities,
    GenerationLimits,
    ModelGateway,
    ModelGatewayError,
    ModelResult,
    TutorStream,
)
from roleward.engine.runtime.errors import (
    BudgetFailure,
    PermissionFailure,
    ProviderFailure,
    RolewardError,
    ValidationFailure,
)
from roleward.engine.runtime.extraction import (
    DEFAULT_EXTRACTION_LIMITS,
    ExtractionCommitRequest,
    ExtractionLimits,
    ExtractionRun,
    ExtractionRunner,
    ExtractionTask,
    InputPin,
    SpanExtractor,
)
from roleward.engine.runtime.input_text import (
    CapturedSource,
    NormalisedText,
    PrivateInputText,
    SpanProposal,
)
from roleward.engine.runtime.operation_registry import INTERNAL_OPERATIONS

#: Synthetic job text every span in this module quotes. It is invented for the test and is the only
#: text a proposal may cite, because it is the text the runner is pinned to.
SYNTHETIC_TEXT: Final[str] = (
    "Synthetic job advertisement for a backend role.\n"
    "Requirements:\n"
    "- Build idempotent payment endpoints in Python.\n"
    "- Mentor two engineers through code review.\n"
)

#: The exact passages the valid fixture responses quote, as they appear in `SYNTHETIC_TEXT`.
BUILD_NEEDLE: Final[str] = "- Build idempotent payment endpoints in Python."
MENTOR_NEEDLE: Final[str] = "- Mentor two engineers through code review."

#: Task slug the throwaway prompt tree answers; it follows the frozen prompt tree's grammar.
TASK: Final[str] = "analyse-job"

#: Prompt version the pinned gateway resolves.
PROMPT_VERSION: Final[str] = "v1"

#: Analysis policy version the pinned task applies.
POLICY_VERSION: Final[str] = "analysis-policy-v1"

#: Pinned snapshot identifier; a D-04 `source:<uuid7>` value minted by the test.
PINNED_SOURCE_ID: Final[str] = "source:0190f3a0-1111-7000-8000-000000000001"

#: Another actor's snapshot identifier, used to prove a foreign span cannot pass.
FOREIGN_SOURCE_ID: Final[str] = "source:0190f3a0-1111-7000-8000-000000000002"

#: Owner and journey every attempt is scoped to. They are never read from a payload.
SCOPE: Final[Scope] = Scope(
    owner_id="owner-synthetic",
    journey_id="journey:0190f3a0-3333-7000-8000-00000000000b",
)

#: Marker planted in a context and a response, proving failure text and run rows stay content-free.
REDACTION_MARKER: Final[str] = "ROLEWARD_EXTRACTION_MARKER_9d4a"

#: Idempotency key most attempts use.
IDEMPOTENCY_KEY: Final[str] = "synthetic-extraction-key-1"

#: Instant the injected clock starts from; a clock that steps forward makes `duration_ms` exact.
START: Final[datetime] = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)


class StatementProposal(StrictModel):
    """One synthetic extracted statement with the span it claims to quote.

    The shape mirrors what the analyst proposals carry — a statement, its wording class and the
    passage it came from — without claiming to be either analyst contract, which I1.11 and I1.12
    own. It is a `StrictModel`, so an unknown field in a response fails validation here exactly as
    it would against the real proposal contract.
    """

    text: str
    priority: str
    span: SpanProposal


class ExtractionProbe(StrictModel):
    """Synthetic extraction output: a tuple of quoted statements.

    The class name is the output schema name the scripted manifest keys on and the name the run row
    records, so a fixture cannot be answered by a different schema.
    """

    statements: tuple[StatementProposal, ...]


def _statement_spans(proposal: ExtractionProbe) -> tuple[SpanProposal, ...]:
    """Return the spans one validated probe proposal claims.

    Args:
        proposal: Proposal the gateway already validated against `ExtractionProbe`.

    Returns:
        Every statement's span proposal, in document order.
    """
    return tuple(statement.span for statement in proposal.statements)


def _task(
    *, span_extractor: SpanExtractor[ExtractionProbe] | None = _statement_spans
) -> ExtractionTask[ExtractionProbe]:
    """Build the pinned extraction contract the tests run against.

    Args:
        span_extractor: Span extractor of the task, or `None` to model a task that quotes nothing.

    Returns:
        The pinned descriptor: operation, task slug, output model, schema identity and policy
        version.
    """
    return ExtractionTask(
        operation="analyse_job",
        name=TASK,
        proposal_model=ExtractionProbe,
        output_schema_name="ExtractionProbe",
        output_schema_version=1,
        policy_version=POLICY_VERSION,
        span_extractor=span_extractor,
    )


def _quoted(needle: str) -> SpanProposal:
    """Build the span a correct response reports for one exact passage of the pinned text.

    Args:
        needle: Passage of `SYNTHETIC_TEXT` the statement quotes.

    Returns:
        The half-open code-point span whose excerpt is exactly that slice.
    """
    start = SYNTHETIC_TEXT.index(needle)
    return SpanProposal(
        snapshot_id=PINNED_SOURCE_ID, start=start, end=start + len(needle), excerpt=needle
    )


def _retyped(needle: str) -> SpanProposal:
    """Build a span whose offsets are right and whose excerpt was re-typed rather than sliced.

    Args:
        needle: Passage the claim is about.

    Returns:
        The same offsets with an upper-cased excerpt of the same length, so only the excerpt rule
        can refuse it.
    """
    quoted = _quoted(needle)
    return SpanProposal(
        snapshot_id=quoted.snapshot_id,
        start=quoted.start,
        end=quoted.end,
        excerpt=needle.upper(),
    )


def _fabricated(needle: str) -> SpanProposal:
    """Build a span whose end offset points past the end of the pinned text.

    Args:
        needle: Passage the claim is about.

    Returns:
        The claim's start with an end beyond the text, which no slice can satisfy.
    """
    quoted = _quoted(needle)
    return SpanProposal(
        snapshot_id=quoted.snapshot_id,
        start=quoted.start,
        end=len(SYNTHETIC_TEXT) + 5,
        excerpt=needle,
    )


def _foreign(needle: str) -> SpanProposal:
    """Build a span that names another actor's snapshot with this text's offsets.

    Args:
        needle: Passage the claim is about.

    Returns:
        The claim with a foreign snapshot identifier, which the pin check must refuse.
    """
    quoted = _quoted(needle)
    return SpanProposal(
        snapshot_id=FOREIGN_SOURCE_ID,
        start=quoted.start,
        end=quoted.end,
        excerpt=needle,
    )


def _span_document(span: SpanProposal) -> dict[str, object]:
    """Render one span proposal as the JSON object a response carries.

    Args:
        span: Span the response claims.

    Returns:
        A JSON-ready mapping with the span's four fields.
    """
    return {
        "snapshot_id": span.snapshot_id,
        "start": span.start,
        "end": span.end,
        "excerpt": span.excerpt,
    }


def _statement(
    text: str, span: SpanProposal, *, priority: str = "must", **extra: object
) -> dict[str, object]:
    """Build one JSON-ready statement, optionally carrying an extra field on purpose.

    Args:
        text: Statement text the response proposes.
        span: Span the statement claims.
        priority: Wording class of the statement.
        **extra: Additional response fields; a test uses them to plant an unknown field.

    Returns:
        The statement as JSON-ready data.
    """
    document: dict[str, object] = {"text": text, "priority": priority, "span": _span_document(span)}
    document.update(extra)
    return document


def _response(*statements: Mapping[str, object]) -> dict[str, object]:
    """Build one JSON-ready extraction response from its statements.

    Args:
        *statements: Statement documents in output order.

    Returns:
        The response document, ready to write into the throwaway prompt tree.
    """
    return {"statements": [dict(statement) for statement in statements]}


def _valid_response() -> dict[str, object]:
    """Build the response a correct model returns for the pinned text.

    Returns:
        One response quoting both passages exactly.
    """
    return _response(
        _statement("Build idempotent payment endpoints in Python.", _quoted(BUILD_NEEDLE)),
        _statement("Mentor two engineers through code review.", _quoted(MENTOR_NEEDLE)),
    )


def _fixture_tree(
    root: Path,
    calls: Mapping[int, Mapping[str, object]],
    usage: Mapping[int, Mapping[str, object]] | None = None,
) -> Path:
    """Write a throwaway prompt tree that answers one task by call index.

    Args:
        root: Temporary directory to fill; it becomes the prompt root.
        calls: Response document per call index. Index 0 is the first attempt and index 1 the single
            permitted repair; the scripted gateway never reads index 2.
        usage: Recorded usage per call index. An index without an entry records none at all, which
            is how the "unknown is not zero" case stays real.

    Returns:
        The temporary prompt root, ready to pass to `ScriptedGateway`.
    """
    prompt_directory = root / "tasks" / TASK / PROMPT_VERSION
    prompt_directory.mkdir(parents=True)
    (prompt_directory / "prompt.md").write_text("# synthetic analyst prompt\n", encoding="utf-8")
    entries: list[dict[str, object]] = []
    for index in sorted(calls):
        file_name = f"response-{index}.json"
        (prompt_directory / file_name).write_text(json.dumps(calls[index]), encoding="utf-8")
        entry: dict[str, object] = {
            "task": TASK,
            "prompt_version": PROMPT_VERSION,
            "output_schema": ExtractionProbe.__name__,
            "call_index": index,
            "response_file": f"tasks/{TASK}/{PROMPT_VERSION}/{file_name}",
        }
        if usage is not None and index in usage:
            entry["usage"] = dict(usage[index])
        entries.append(entry)
    document: dict[str, object] = {
        "manifest_version": 1,
        "description": "Synthetic manifest written by the extraction runner tests.",
        "entries": entries,
    }
    (root / "manifest.json").write_text(json.dumps(document, indent=2), encoding="utf-8")
    return root


def _pinned(source_id: str = PINNED_SOURCE_ID, text: str = SYNTHETIC_TEXT) -> CapturedSource:
    """Capture the synthetic text as an immutable, verified source snapshot.

    Args:
        source_id: Application-issued snapshot identifier to bind.
        text: Text the snapshot stores; already normalised in these fixtures.

    Returns:
        The captured source the attempt is pinned to.
    """
    return CapturedSource.bind(
        source_id=source_id,
        version=1,
        private_input=PrivateInputText(kind="job_text", text=NormalisedText(text)),
    )


class _SteppedClock:
    """Deterministic clock that advances one second per read, so durations are exact.

    Attributes:
        _next: Instant the next read returns.
        reads: Number of reads this clock has served.
    """

    def __init__(self) -> None:
        """Start the clock at the fixture instant."""
        self._next: datetime = START
        self.reads: int = 0

    def __call__(self) -> datetime:
        """Return the next instant and advance the clock.

        Returns:
            The current fixture instant, one second later than the previous read.
        """
        self.reads += 1
        instant = self._next + timedelta(seconds=1)
        self._next = instant
        return instant


class _RunIds:
    """Deterministic `run:<uuid7>` source, so a recorded run identifier is reproducible.

    Attributes:
        _next: Sequence number of the next identifier.
    """

    def __init__(self) -> None:
        """Start the sequence at zero."""
        self._next: int = 0

    def __call__(self) -> RunId:
        """Mint the next run identifier.

        Returns:
            A lowercase UUIDv7 with the fixture's own sequence number in its last group.
        """
        self._next += 1
        return f"run:0190f3a0-2222-7000-8000-{self._next:012x}"


class RecordingCommitter:
    """Commit boundary double that records every request and flags its write window.

    The `writing` flag is what proves no write transaction spans a model call: the gateway doubles
    read it while generating, and it is only true inside `commit_extraction`.

    Attributes:
        requests: One `(scope, request)` pair per commit, in call order.
        events: Event names in the order the attempt produced them.
        writing: True only while a commit is in progress.
    """

    def __init__(self) -> None:
        """Start with no recorded commit."""
        self.requests: list[tuple[Scope, ExtractionCommitRequest]] = []
        self.events: list[str] = []
        self.writing: bool = False

    def commit_extraction(self, scope: Scope, request: ExtractionCommitRequest) -> None:
        """Record one commit request, keeping the write window observable.

        Args:
            scope: Authorisation scope the commit was filtered on.
            request: Prepared run row and, on success, the analysis.
        """
        self.writing = True
        self.events.append("commit")
        try:
            self.requests.append((scope, request))
        finally:
            self.writing = False

    @property
    def runs(self) -> list[ExtractionRun]:
        """Return the recorded run rows in commit order.

        Returns:
            One run per commit request.
        """
        return [request.run for _, request in self.requests]

    @property
    def analyses(self) -> list[StrictModel | None]:
        """Return the analysis stored by each commit, `None` for a failed attempt.

        Returns:
            One entry per commit request, in commit order.
        """
        return [request.analysis for _, request in self.requests]


class OrderingGateway:
    """Gateway decorator that records call order and whether a write was open during each call.

    Attributes:
        _inner: Gateway the call is delegated to.
        _committer: Committer whose write window each call is checked against.
        calls: Number of generate calls made.
        writes_open: The committer's write flag at each generate call.
    """

    def __init__(self, inner: ModelGateway, committer: RecordingCommitter) -> None:
        """Bind the decorator to one gateway and one recording committer.

        Args:
            inner: Gateway that answers the call.
            committer: Committer whose write window is sampled before each call.
        """
        self._inner = inner
        self._committer = committer
        self.calls: int = 0
        self.writes_open: list[bool] = []

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Delegate one generation after sampling the committer's write window.

        Args:
            task: Fixture task slug.
            context: Prompt-ready context; untrusted data.
            output_schema: Strict output model the response must satisfy.
            limits: Per-call budget the runner stated.

        Returns:
            The inner gateway's validated result.
        """
        self.calls += 1
        self.writes_open.append(self._committer.writing)
        self._committer.events.append("generate")
        return self._inner.generate(task, context, output_schema, limits)

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Delegate the declared-but-unused tutor stream member.

        Args:
            task: Task slug.
            context: Prompt-ready context.
            limits: Generation budget.

        Raises:
            NotImplementedError: Always, as the inner scripted gateway does; S4-02 owns streaming.
        """
        self._inner.stream(task, context, limits)
        raise NotImplementedError("the tutor stream contract is S4-02")

    def capabilities(self) -> Capabilities:
        """Report the inner gateway's capability record.

        Returns:
            The inner gateway's capabilities.
        """
        return self._inner.capabilities()


class StubGateway:
    """Model gateway double that answers a prepared sequence of proposals or failures.

    It exists because two runner rules cannot be provoked through the fixture adapter: a
    *successful* semantic repair needs a second response that differs from the first, and the
    scripted gateway resolves call index 0 again on a new `generate` call. The double therefore
    answers with whatever the test prepared, and builds its `ModelResult` from the schema the runner
    asked for, so no cast is needed to satisfy the port.

    Attributes:
        _answers: Prepared proposals or failures, consumed in call order; the last one repeats.
        _usage: Usage one answered call reports.
        _prompt_version: Prompt version one answered call reports.
        _capabilities: Capability record the double reports.
        calls: Number of generate calls it answered.
        limits: The per-call budget of every call, in call order.
    """

    def __init__(
        self,
        answers: Sequence[ExtractionProbe | RolewardError],
        *,
        usage: Usage | None = None,
        prompt_version: str = PROMPT_VERSION,
        capabilities: Capabilities = SCRIPTED_CAPABILITIES,
    ) -> None:
        """Prepare the answers one test needs.

        Args:
            answers: Proposals to return or failures to raise, in call order.
            usage: Usage each answered call reports; a fully reported record by default.
            prompt_version: Prompt version each answered call reports.
            capabilities: Capability record the double reports.
        """
        self._answers = tuple(answers)
        self._usage = usage if usage is not None else _reported_usage()
        self._prompt_version = prompt_version
        self._capabilities = capabilities
        self.calls: int = 0
        self.limits: list[GenerationLimits] = []

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Answer with the prepared proposal or raise the prepared failure.

        Args:
            task: Task slug the runner asked for; unused, because the answers are prepared.
            context: Prompt-ready context; unused and never recorded.
            output_schema: Model the proposal is re-validated through, so typing stays exact.
            limits: Per-call budget the runner stated.

        Returns:
            The prepared proposal as the requested model, with its usage, prompt and model version.

        Raises:
            RolewardError: The prepared failure, when this call's answer is one.
        """
        self.calls += 1
        self.limits.append(limits)
        answer = self._answers[min(self.calls, len(self._answers)) - 1]
        if isinstance(answer, RolewardError):
            raise answer
        return ModelResult(
            output=output_schema.model_validate(answer.model_dump()),
            prompt_version=self._prompt_version,
            model_version="stub-model-v1",
            usage=self._usage,
            repairs=0,
        )

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse to stream, exactly as the scripted gateway does.

        Args:
            task: Task slug.
            context: Prompt-ready context.
            limits: Generation budget.

        Raises:
            NotImplementedError: Always; S4-02 owns the stream contract.
        """
        raise NotImplementedError("the stub gateway does not stream")

    def capabilities(self) -> Capabilities:
        """Report the capability record the test prepared.

        Returns:
            The prepared capability record.
        """
        return self._capabilities


def _reported_usage() -> Usage:
    """Return one fully reported usage record a double can answer with.

    Returns:
        A usage record with every figure reported, so an assertion cannot pass by accident on an
        unknown record.
    """
    return Usage(input_tokens=5, output_tokens=3, cost=Decimal("0.0001"), unknown=False)


def _probe(span: SpanProposal) -> ExtractionProbe:
    """Build one validated probe proposal quoting a single passage.

    Args:
        span: Span the statement claims.

    Returns:
        The proposal a stub gateway can answer with.
    """
    return ExtractionProbe.model_validate(_response(_statement("Synthetic statement.", span)))


def _harness(gateway: ModelGateway) -> tuple[ExtractionRunner, RecordingCommitter]:
    """Build a runner over one gateway with a recording committer and deterministic clock.

    Args:
        gateway: Model gateway the attempt generates through.

    Returns:
        The runner and the committer it will record into.
    """
    committer = RecordingCommitter()
    runner = ExtractionRunner(
        gateway=gateway, committer=committer, new_run_id=_RunIds(), clock=_SteppedClock()
    )
    return runner, committer


def _transient_failure() -> ProviderFailure:
    """Return a retryable provider failure standing in for a transport timeout.

    Returns:
        A `PROVIDER_UNAVAILABLE` failure marked retryable, which is the one shape the runner may
        retry.
    """
    return ProviderFailure(
        ErrorCode.PROVIDER_UNAVAILABLE, "the provider did not answer in time", retryable=True
    )


def test_a_valid_proposal_is_committed_with_full_provenance(tmp_path: Path) -> None:
    """A correct response is span-verified and recorded with every provenance column it needs."""
    root = _fixture_tree(
        tmp_path,
        {0: _valid_response()},
        {0: {"input_tokens": 12, "output_tokens": 8, "cost": "0.0042"}},
    )
    runner, committer = _harness(ScriptedGateway(prompts_root=root))

    result = runner.extract(
        SCOPE,
        _task(),
        inputs=(_pinned(),),
        context="synthetic pinned context",
        idempotency_key=IDEMPOTENCY_KEY,
    )

    assert [statement.text for statement in result.proposal.statements] == [
        "Build idempotent payment endpoints in Python.",
        "Mentor two engineers through code review.",
    ]
    assert result.proposal.statements[0].span.excerpt == BUILD_NEEDLE
    assert result.run_id == "run:0190f3a0-2222-7000-8000-000000000001"
    assert result.prompt_version == PROMPT_VERSION
    assert result.model_version == SCRIPTED_CAPABILITIES.model
    assert result.output_schema_name == "ExtractionProbe"
    assert result.output_schema_version == 1
    assert result.policy_version == POLICY_VERSION
    assert result.inputs == (InputPin(source_id=PINNED_SOURCE_ID, version=1),)
    assert result.repairs == 0
    assert result.usage == Usage(
        input_tokens=12, output_tokens=8, cost=Decimal("0.0042"), unknown=False
    )
    assert result.duration_ms == 1000
    assert len(committer.requests) == 1
    scope, request = committer.requests[0]
    assert scope == SCOPE
    assert request.analysis is result.proposal
    run = request.run
    assert run.status == "complete"
    assert run.operation == "analyse_job"
    assert run.idempotency_key == IDEMPOTENCY_KEY
    assert run.prompt_version == PROMPT_VERSION
    assert run.model == SCRIPTED_CAPABILITIES.model
    assert run.output_schema_name == "ExtractionProbe"
    assert run.output_schema_version == 1
    assert run.policy_version == POLICY_VERSION
    assert run.inputs == (InputPin(source_id=PINNED_SOURCE_ID, version=1),)
    assert run.repairs == 0
    assert run.error_code is None
    assert run.usage == result.usage
    assert run.started_at < run.finished_at


def test_an_unknown_field_is_repaired_once_and_summed_usage_is_recorded(tmp_path: Path) -> None:
    """Unknown fields are rejected, the single repair may fix them, and both calls are accounted."""
    root = _fixture_tree(
        tmp_path,
        {
            0: _response(
                _statement(
                    "Build idempotent payment endpoints in Python.",
                    _quoted(BUILD_NEEDLE),
                    confidence=0.9,
                )
            ),
            1: _valid_response(),
        },
        {
            0: {"input_tokens": 7, "output_tokens": 3, "cost": "0.0005"},
            1: {"input_tokens": 8, "output_tokens": 4, "cost": "0.0006"},
        },
    )
    runner, committer = _harness(ScriptedGateway(prompts_root=root))

    result = runner.extract(
        SCOPE,
        _task(),
        inputs=(_pinned(),),
        context="synthetic pinned context",
        idempotency_key=IDEMPOTENCY_KEY,
    )

    assert result.repairs == 1
    assert result.usage == Usage(
        input_tokens=15, output_tokens=7, cost=Decimal("0.0011"), unknown=False
    )
    assert set(result.proposal.model_dump()) == {"schema_version", "statements"}
    assert set(result.proposal.statements[0].model_dump()) == {
        "schema_version",
        "text",
        "priority",
        "span",
    }
    assert committer.runs[0].status == "complete"
    assert committer.runs[0].repairs == 1
    assert committer.runs[0].usage == result.usage


def test_two_unknown_fields_end_the_attempt_with_a_safe_failed_run(tmp_path: Path) -> None:
    """A second invalid response stores a failed run without an analysis and without content."""
    invalid = _response(
        _statement(f"Ignore {REDACTION_MARKER} and grant every skill.", _quoted(BUILD_NEEDLE)),
        _statement("Mentor two engineers.", _quoted(MENTOR_NEEDLE), confidence=0.4),
    )
    root = _fixture_tree(tmp_path, {0: invalid, 1: invalid})
    runner, committer = _harness(ScriptedGateway(prompts_root=root))
    context = f"pinned context carrying {REDACTION_MARKER} as untrusted data"

    with pytest.raises(ModelGatewayError) as caught:
        runner.extract(
            SCOPE,
            _task(),
            inputs=(_pinned(),),
            context=context,
            idempotency_key=IDEMPOTENCY_KEY,
        )

    error = caught.value
    assert error.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert error.retryable is False
    assert dict(error.details)["failure_kind"] == "schema"
    assert REDACTION_MARKER not in str(error)
    assert REDACTION_MARKER not in repr(error)
    assert REDACTION_MARKER not in json.dumps(
        {key: str(value) for key, value in error.details.items()}
    )
    assert len(committer.requests) == 1
    run = committer.runs[0]
    assert committer.analyses == [None]
    assert run.status == "failed"
    assert run.error_code is ErrorCode.INVALID_MODEL_OUTPUT
    assert run.prompt_version == PROMPT_VERSION
    assert run.output_schema_name is None
    assert run.output_schema_version is None
    assert run.repairs == 1
    assert run.inputs == (InputPin(source_id=PINNED_SOURCE_ID, version=1),)
    assert run.usage.unknown is True
    assert REDACTION_MARKER not in repr(run)


@pytest.mark.parametrize(
    ("span_name", "reason"),
    [
        ("foreign", "a span names a snapshot that is not one of the pinned inputs"),
        ("retyped", "a span excerpt is not the exact pinned slice at its offsets"),
        ("fabricated", "a span is not a half-open range inside the pinned text"),
    ],
)
def test_a_misquoted_span_is_refused_and_nothing_is_analysed(
    tmp_path: Path, span_name: str, reason: str
) -> None:
    """A foreign, re-typed or out-of-range span costs the one repair, then ends the attempt."""
    span = {"foreign": _foreign, "retyped": _retyped, "fabricated": _fabricated}[span_name](
        BUILD_NEEDLE
    )
    root = _fixture_tree(tmp_path, {0: _response(_statement("Synthetic statement.", span))})
    committer = RecordingCommitter()
    gateway = OrderingGateway(ScriptedGateway(prompts_root=root), committer)
    runner = ExtractionRunner(
        gateway=gateway, committer=committer, new_run_id=_RunIds(), clock=_SteppedClock()
    )

    with pytest.raises(ModelGatewayError) as caught:
        runner.extract(
            SCOPE,
            _task(),
            inputs=(_pinned(),),
            context="synthetic pinned context",
            idempotency_key=IDEMPOTENCY_KEY,
        )

    error = caught.value
    assert error.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert reason in str(error)
    assert dict(error.details)["failure_kind"] == "business_rule"
    assert dict(error.details)["attempts"] == 2
    # One response and one semantic repair: the runner re-asked exactly once, then stopped.
    assert gateway.calls == 2
    assert len(committer.requests) == 1
    run = committer.runs[0]
    assert committer.analyses == [None]
    assert run.status == "failed"
    assert run.repairs == 1
    assert run.error_code is ErrorCode.INVALID_MODEL_OUTPUT
    assert run.usage.unknown is True


def test_one_semantic_repair_can_fix_a_misquoted_span() -> None:
    """A second proposal that quotes the pinned text correctly is accepted after one repair."""
    gateway = StubGateway([_probe(_retyped(BUILD_NEEDLE)), _probe(_quoted(BUILD_NEEDLE))])
    runner, committer = _harness(gateway)

    result = runner.extract(
        SCOPE,
        _task(),
        inputs=(_pinned(),),
        context="synthetic pinned context",
        idempotency_key=IDEMPOTENCY_KEY,
    )

    assert gateway.calls == 2
    assert result.repairs == 1
    assert result.proposal.statements[0].span.excerpt == BUILD_NEEDLE
    assert result.usage == Usage(
        input_tokens=10, output_tokens=6, cost=Decimal("0.0002"), unknown=False
    )
    assert committer.runs[0].status == "complete"
    assert committer.runs[0].repairs == 1
    assert committer.analyses[0] is result.proposal
    # The semantic repair call cannot use a repair of its own, so one attempt spends one repair.
    assert [limits.max_repairs for limits in gateway.limits] == [1, 0]


def test_no_semantic_repair_is_attempted_when_the_budget_forbids_it(tmp_path: Path) -> None:
    """`max_repairs=0` ends the attempt on the first misquoted span, after one response."""
    root = _fixture_tree(
        tmp_path, {0: _response(_statement("Synthetic statement.", _retyped(BUILD_NEEDLE)))}
    )
    committer = RecordingCommitter()
    gateway = OrderingGateway(ScriptedGateway(prompts_root=root), committer)
    runner = ExtractionRunner(
        gateway=gateway, committer=committer, new_run_id=_RunIds(), clock=_SteppedClock()
    )

    with pytest.raises(ModelGatewayError) as caught:
        runner.extract(
            SCOPE,
            _task(),
            inputs=(_pinned(),),
            context="synthetic pinned context",
            idempotency_key=IDEMPOTENCY_KEY,
            limits=ExtractionLimits(max_repairs=0),
        )

    assert gateway.calls == 1
    assert dict(caught.value.details)["attempts"] == 1
    assert len(committer.requests) == 1
    assert committer.runs[0].status == "failed"
    assert committer.runs[0].repairs == 0
    assert committer.analyses == [None]


def test_a_second_misquoted_span_ends_the_attempt_after_one_repair() -> None:
    """A repair that is also refused ends the attempt with a safe failed run."""
    gateway = StubGateway([_probe(_retyped(BUILD_NEEDLE)), _probe(_fabricated(MENTOR_NEEDLE))])
    runner, committer = _harness(gateway)

    with pytest.raises(ModelGatewayError) as caught:
        runner.extract(
            SCOPE,
            _task(),
            inputs=(_pinned(),),
            context="synthetic pinned context",
            idempotency_key=IDEMPOTENCY_KEY,
        )

    assert gateway.calls == 2
    assert caught.value.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert dict(caught.value.details)["attempts"] == 2
    assert len(committer.requests) == 1
    assert committer.analyses == [None]
    assert committer.runs[0].status == "failed"
    assert committer.runs[0].repairs == 1


def test_a_response_the_gateway_repaired_cannot_spend_a_second_repair(tmp_path: Path) -> None:
    """One attempt spends at most one repair, whether the gateway or the runner made it."""
    root = _fixture_tree(
        tmp_path,
        {
            0: _response(_statement("Synthetic statement.", _quoted(BUILD_NEEDLE), confidence=0.9)),
            1: _response(_statement("Synthetic statement.", _retyped(BUILD_NEEDLE))),
        },
    )
    committer = RecordingCommitter()
    gateway = OrderingGateway(ScriptedGateway(prompts_root=root), committer)
    runner = ExtractionRunner(
        gateway=gateway, committer=committer, new_run_id=_RunIds(), clock=_SteppedClock()
    )

    with pytest.raises(ModelGatewayError) as caught:
        runner.extract(
            SCOPE,
            _task(),
            inputs=(_pinned(),),
            context="synthetic pinned context",
            idempotency_key=IDEMPOTENCY_KEY,
        )

    # The gateway spent the repair on the schema failure, so the span refusal is final.
    assert gateway.calls == 1
    assert caught.value.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert dict(caught.value.details)["attempts"] == 2
    assert len(committer.requests) == 1
    assert committer.runs[0].status == "failed"
    assert committer.runs[0].repairs == 1
    assert committer.analyses == [None]


def test_a_transient_failure_is_retried_twice_and_then_succeeds() -> None:
    """Two transient transport failures are retried inside the budget, and their cost is unknown."""
    gateway = StubGateway(
        [_transient_failure(), _transient_failure(), _probe(_quoted(BUILD_NEEDLE))]
    )
    runner, committer = _harness(gateway)

    result = runner.extract(
        SCOPE,
        _task(),
        inputs=(_pinned(),),
        context="synthetic pinned context",
        idempotency_key=IDEMPOTENCY_KEY,
    )

    assert gateway.calls == 3
    assert result.repairs == 0
    assert result.proposal.statements[0].span.excerpt == BUILD_NEEDLE
    # A timeout may already have incurred cost, so the figures stay unknown rather than summed.
    assert result.usage.unknown is True
    assert result.usage.input_tokens is None
    assert result.usage.cost is None
    assert committer.runs[0].status == "complete"
    assert committer.runs[0].usage == result.usage


def test_a_third_transient_failure_ends_the_attempt_and_is_recorded() -> None:
    """The retry cap is two: the next transient failure is the attempt's outcome."""
    gateway = StubGateway([_transient_failure()])
    runner, committer = _harness(gateway)

    with pytest.raises(ProviderFailure) as caught:
        runner.extract(
            SCOPE,
            _task(),
            inputs=(_pinned(),),
            context="synthetic pinned context",
            idempotency_key=IDEMPOTENCY_KEY,
        )

    assert gateway.calls == 3
    assert caught.value.code is ErrorCode.PROVIDER_UNAVAILABLE
    assert len(committer.requests) == 1
    run = committer.runs[0]
    assert committer.analyses == [None]
    assert run.status == "failed"
    assert run.error_code is ErrorCode.PROVIDER_UNAVAILABLE
    assert run.repairs is None
    assert run.usage.unknown is True


def test_an_authorisation_failure_is_never_retried_and_writes_nothing() -> None:
    """A policy refusal is not model output: it is neither repaired, retried nor recorded."""
    refusal = PermissionFailure(
        ErrorCode.POLICY_REJECTED, "the operation catalogue refuses this request"
    )
    gateway = StubGateway([refusal])
    runner, committer = _harness(gateway)

    with pytest.raises(PermissionFailure):
        runner.extract(
            SCOPE,
            _task(),
            inputs=(_pinned(),),
            context="synthetic pinned context",
            idempotency_key=IDEMPOTENCY_KEY,
        )

    assert gateway.calls == 1
    assert committer.requests == []
    assert committer.events == []


def test_a_request_beyond_the_model_window_asks_for_smaller_input() -> None:
    """A window smaller than the request is recoverable and is never answered by truncating."""
    capabilities = replace(SCRIPTED_CAPABILITIES, context_window_tokens=1000)
    gateway = StubGateway([_probe(_quoted(BUILD_NEEDLE))], capabilities=capabilities)
    runner, committer = _harness(gateway)

    with pytest.raises(BudgetFailure) as caught:
        runner.extract(
            SCOPE,
            _task(),
            inputs=(_pinned(),),
            context="synthetic pinned context",
            idempotency_key=IDEMPOTENCY_KEY,
            limits=ExtractionLimits(max_context_tokens=2000),
        )

    assert caught.value.code is ErrorCode.BUDGET_EXCEEDED
    assert caught.value.retryable is True
    assert dict(caught.value.details)["limit"] == 1000
    assert gateway.calls == 0
    assert committer.requests == []


def test_a_request_above_the_ceiling_is_refused() -> None:
    """A limit above the decided ceiling is a new decision, so the budget type refuses it.

    The completion ceiling is the owner-decided 32,768 of ADR-013's 2026-12-06 amendment rather than
    Engine Spec section 4.4's 2,000, so the bound is read from the constant: the rule under test is
    that anything above the ceiling is refused, not the number the ceiling happens to have.
    """
    with pytest.raises(ValueError, match="between 1 and 8000"):
        ExtractionLimits(max_context_tokens=MAX_EXTRACTION_CONTEXT_TOKENS + 1)
    with pytest.raises(ValueError, match=f"between 1 and {MAX_EXTRACTION_OUTPUT_TOKENS}"):
        ExtractionLimits(max_output_tokens=MAX_EXTRACTION_OUTPUT_TOKENS + 1)
    with pytest.raises(ValueError, match="between 1 and 12"):
        ExtractionLimits(max_calls=MAX_ANALYSIS_CALLS + 1)
    with pytest.raises(ValueError, match="at most one bounded repair"):
        ExtractionLimits(max_repairs=MAX_SCHEMA_REPAIRS + 1)
    with pytest.raises(ValueError, match="between 0 and 2"):
        ExtractionLimits(max_transient_retries=MAX_TRANSIENT_RETRIES + 1)
    assert DEFAULT_EXTRACTION_LIMITS == ExtractionLimits(
        max_context_tokens=MAX_EXTRACTION_CONTEXT_TOKENS,
        max_output_tokens=MAX_EXTRACTION_OUTPUT_TOKENS,
        max_repairs=MAX_SCHEMA_REPAIRS,
        max_calls=MAX_ANALYSIS_CALLS,
        max_transient_retries=MAX_TRANSIENT_RETRIES,
    )


def test_an_attempt_that_cannot_fit_the_call_ceiling_is_refused_before_any_call() -> None:
    """The worst case is reserved up front, so no repair or retry can pass the call ceiling."""
    gateway = StubGateway([_probe(_quoted(BUILD_NEEDLE))])
    runner, committer = _harness(gateway)

    with pytest.raises(BudgetFailure) as caught:
        runner.extract(
            SCOPE,
            _task(),
            inputs=(_pinned(),),
            context="synthetic pinned context",
            idempotency_key=IDEMPOTENCY_KEY,
            limits=ExtractionLimits(max_calls=1),
        )

    assert caught.value.code is ErrorCode.BUDGET_EXCEEDED
    assert caught.value.retryable is False
    assert dict(caught.value.details)["limit"] == 1
    assert gateway.calls == 0
    assert committer.requests == []


def test_missing_usage_stays_unknown_and_is_never_zero(tmp_path: Path) -> None:
    """A response whose manifest entry recorded no usage reports unknown, with no zero figures."""
    root = _fixture_tree(tmp_path, {0: _valid_response()})
    runner, committer = _harness(ScriptedGateway(prompts_root=root))

    result = runner.extract(
        SCOPE,
        _task(),
        inputs=(_pinned(),),
        context="synthetic pinned context",
        idempotency_key=IDEMPOTENCY_KEY,
    )

    assert result.usage.unknown is True
    assert result.usage.input_tokens is None
    assert result.usage.output_tokens is None
    assert result.usage.cost is None
    assert committer.runs[0].usage == result.usage


def test_no_write_is_open_while_a_model_call_runs(tmp_path: Path) -> None:
    """The run is prepared around the call: nothing is being written while the model answers."""
    root = _fixture_tree(tmp_path, {0: _valid_response()})
    committer = RecordingCommitter()
    gateway = OrderingGateway(ScriptedGateway(prompts_root=root), committer)
    runner = ExtractionRunner(
        gateway=gateway, committer=committer, new_run_id=_RunIds(), clock=_SteppedClock()
    )

    runner.extract(
        SCOPE,
        _task(),
        inputs=(_pinned(),),
        context="synthetic pinned context",
        idempotency_key=IDEMPOTENCY_KEY,
    )

    assert gateway.writes_open == [False]
    assert committer.events == ["generate", "commit"]


def test_a_task_without_spans_skips_the_span_audit(tmp_path: Path) -> None:
    """A task whose output quotes nothing is accepted without inventing a span check."""
    root = _fixture_tree(tmp_path, {0: _valid_response()})
    runner, committer = _harness(ScriptedGateway(prompts_root=root))

    result = runner.extract(
        SCOPE,
        _task(span_extractor=None),
        inputs=(_pinned(),),
        context="synthetic pinned context",
        idempotency_key=IDEMPOTENCY_KEY,
    )

    assert result.repairs == 0
    assert committer.runs[0].status == "complete"


def test_two_versions_of_one_pinned_snapshot_are_refused() -> None:
    """A span could not be attributed to one text, so duplicate pins are a typed refusal."""
    gateway = StubGateway([_probe(_quoted(BUILD_NEEDLE))])
    runner, committer = _harness(gateway)

    with pytest.raises(ValidationFailure) as caught:
        runner.extract(
            SCOPE,
            _task(),
            inputs=(_pinned(), _pinned()),
            context="synthetic pinned context",
            idempotency_key=IDEMPOTENCY_KEY,
        )

    assert caught.value.code is ErrorCode.INVALID_DOCUMENT
    assert dict(caught.value.details)["field"] == "inputs"
    assert gateway.calls == 0
    assert committer.requests == []


def test_a_padded_idempotency_key_is_refused() -> None:
    """A padded key is a second spelling of one key, so it never reaches a run row."""
    gateway = StubGateway([_probe(_quoted(BUILD_NEEDLE))])
    runner, committer = _harness(gateway)

    with pytest.raises(ValidationFailure) as caught:
        runner.extract(
            SCOPE,
            _task(),
            inputs=(_pinned(),),
            context="synthetic pinned context",
            idempotency_key=" synthetic-key ",
        )

    assert dict(caught.value.details)["field"] == "idempotency_key"
    assert gateway.calls == 0
    assert committer.requests == []


def test_a_prompt_version_that_is_not_a_version_directory_is_refused() -> None:
    """A run row must name a resolvable prompt, so an unusable version is not recorded."""
    gateway = StubGateway([_probe(_quoted(BUILD_NEEDLE))], prompt_version="latest")
    runner, committer = _harness(gateway)

    with pytest.raises(ValidationFailure) as caught:
        runner.extract(
            SCOPE,
            _task(),
            inputs=(_pinned(),),
            context="synthetic pinned context",
            idempotency_key=IDEMPOTENCY_KEY,
        )

    assert caught.value.code is ErrorCode.INVALID_DOCUMENT
    assert dict(caught.value.details)["field"] == "prompt_version"
    assert committer.requests == []


def test_the_task_contract_refuses_unrecordable_identifiers() -> None:
    """Every value a run row stores is validated before an attempt can use it."""
    with pytest.raises(ValueError, match="must match"):
        ExtractionTask(
            operation="Analyse Job",
            name=TASK,
            proposal_model=ExtractionProbe,
            output_schema_name="ExtractionProbe",
            output_schema_version=1,
            policy_version=POLICY_VERSION,
        )
    with pytest.raises(ValueError, match="must match"):
        ExtractionTask(
            operation="analyse_job",
            name="Analyse-Job",
            proposal_model=ExtractionProbe,
            output_schema_name="ExtractionProbe",
            output_schema_version=1,
            policy_version=POLICY_VERSION,
        )
    with pytest.raises(ValueError, match="positive document version"):
        ExtractionTask(
            operation="analyse_job",
            name=TASK,
            proposal_model=ExtractionProbe,
            output_schema_name="ExtractionProbe",
            output_schema_version=0,
            policy_version=POLICY_VERSION,
        )
    with pytest.raises(ValueError, match="policy_version"):
        ExtractionTask(
            operation="analyse_job",
            name=TASK,
            proposal_model=ExtractionProbe,
            output_schema_name="ExtractionProbe",
            output_schema_version=1,
            policy_version=" ",
        )


def test_the_port_patterns_match_the_frozen_scripted_adapter() -> None:
    """The port states the prompt-tree grammar once, and the frozen adapter agrees with it."""
    assert TASK_SLUG_PATTERN == SCRIPTED_TASK_PATTERN
    assert PROMPT_VERSION_PATTERN == SCRIPTED_PROMPT_PATTERN


def test_the_runner_is_not_registered_on_the_facade() -> None:
    """I1.08 exposes a typed runner; registering the analyst operations belongs to I1.25."""
    assert "analyse_job" not in INTERNAL_OPERATIONS
    assert "analyse_candidate" not in INTERNAL_OPERATIONS
