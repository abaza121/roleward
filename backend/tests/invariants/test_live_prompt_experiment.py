"""INF-LIVE-01 offline invariants: the plan, the cap, the closed receipt and the prompt gate.

The experiment is a live developer command, but six of its properties are arithmetic, schema and
configuration facts that need no provider: the owner's 2 USD cap, the conservative charge for a call
whose usage nobody reported, the stop reasons, a validation refusal as a row, the receipt's closed
shape, and the experimental prompts staying unregistered. The seventh property is absence itself:
the module opens no socket and reads its credential from the process environment only.

Every case is offline. The provider is an in-memory `httpx.MockTransport` double answering the
capability probe and a scripted generation, the ledger is a real migrated SQLite file copied per
test, and every instant comes from a fixed clock, so no socket is opened, no provider account is
touched, no credential is needed and two runs produce the same figures.
"""

from __future__ import annotations

import ast
import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
from pydantic import SecretStr

from roleward.adapters.llm.inference_diagnostics import (
    DOCUMENTED_REASONING_MODEL,
    ReasoningEffort,
)
from roleward.adapters.llm.scripted import (
    PROMPTS_ROOT,
    MissingFixtureError,
    ScriptedGateway,
    load_prompt_manifest,
)
from roleward.dev import live_prompt_experiment as experiment
from roleward.dev.live import LiveSmokeConfig
from roleward.dev.live_prompt_experiment import (
    APPROVED_EXPERIMENT_MICRO_USD,
    EXPERIMENT_CONTEXT_TOKENS,
    EXPERIMENT_OUTPUT_TOKENS,
    CellOutcome,
    ExperimentPlan,
    ExperimentRefusal,
    ExperimentReport,
    run_experiment,
    write_receipt,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.runtime import job_analysis
from roleward.engine.runtime.input_text import CapturedSource, PrivateInputText
from roleward.engine.runtime.knowledge_seed import SeedCatalog, load_committed_seed
from roleward.engine.runtime.live_budget import price_micro_usd

#: Synthetic model identifier; it is the model the published `low` reasoning profile belongs to.
MODEL: Final[str] = DOCUMENTED_REASONING_MODEL

#: Synthetic endpoint and credential; the credential is planted so a log can be checked for it.
BASE_URL: Final[str] = "https://deploy.test/api/v1"
CREDENTIAL: Final[str] = "synthetic-credential-not-a-real-key"

#: Literal instant; no test reads the wall clock.
CLOCK: Final[datetime] = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)

#: The exact sentence every scripted explicit requirement quotes, without its leading list marker.
QUOTED_SENTENCE: Final[str] = (
    "Python experience required: the services you will maintain are Python."
)

#: Usage a scripted valid generation reports: small, deterministic and synthetic.
GENERATION_USAGE: Final[Mapping[str, object]] = {"prompt_tokens": 800, "completion_tokens": 900}

#: Usage every probe completion reports; the aggregate is priced from these counts.
PROBE_USAGE: Final[Mapping[str, object]] = {"prompt_tokens": 25, "completion_tokens": 147}

#: Text a scripted response carries and a receipt must never publish.
RESPONSE_MARKER: Final[str] = "The team size is never stated."

#: Keys the JSON receipt must hold, and nothing else.
RECEIPT_KEYS: Final[frozenset[str]] = frozenset(
    {
        "approval_micros",
        "calls",
        "cells",
        "created_at",
        "model",
        "spent_micros",
        "stopped_reason",
    }
)

#: Keys every receipt row must hold, and nothing else.
CELL_KEYS: Final[frozenset[str]] = frozenset(
    {
        "charged_micros",
        "cost_micros",
        "error_code",
        "explicit",
        "inferred",
        "input_tokens",
        "latency_ms",
        "output_tokens",
        "prompt_version",
        "reasoning_effort",
        "requirements",
        "sample_index",
        "unknowns",
        "validated",
        "verified_spans",
    }
)

#: Engine renderer read by name for the drift gate, so no private name is imported at runtime.
CONTEXT_RENDERER: Final[str] = "_analyst_context"

#: Modules no socket-opening code may import; the engine's HTTP client is the only transport.
SOCKET_MODULES: Final[frozenset[str]] = frozenset(
    {"http.client", "requests", "socket", "ssl", "urllib.request"}
)


def _clock() -> datetime:
    """Return the fixed instant every receipt and spend row records.

    Returns:
        The module's one literal timestamp.
    """
    return CLOCK


def _frozen_monotonic() -> float:
    """Return a constant monotonic reading, so a cell's latency is exactly zero.

    Returns:
        Zero, which no elapsed bound can trip.
    """
    return 0.0


class _SteppingMonotonic:
    """Monotonic source that advances one second per reading, for the elapsed-bound case."""

    def __init__(self, step: float = 1.0) -> None:
        """Prepare the source just below zero, so the first reading is the step.

        Args:
            step: Seconds every reading adds to the previous one.
        """
        self._now = -step
        self._step = step

    def __call__(self) -> float:
        """Return the next reading.

        Returns:
            The previous reading plus the step.
        """
        self._now += self._step
        return self._now


def _config() -> LiveSmokeConfig:
    """Build the provider facts every mocked case runs with.

    Returns:
        The configuration with the synthetic credential held as `SecretStr` and no transport retry.
    """
    return LiveSmokeConfig(
        base_url=BASE_URL,
        model=MODEL,
        api_key=SecretStr(CREDENTIAL),
        timeout_seconds=5,
        max_retries=0,
    )


def _plan(
    *,
    budget_micro_usd: int = APPROVED_EXPERIMENT_MICRO_USD,
    max_calls: int = 1,
    max_elapsed_seconds: int = 60,
    samples: int = 1,
) -> ExperimentPlan:
    """Build one small experiment plan for a mocked case.

    Args:
        budget_micro_usd: Enforced cap in integer micro-USD.
        max_calls: Cells the run may execute.
        max_elapsed_seconds: Wall-clock bound in seconds.
        samples: Repeats per prompt/effort pair.

    Returns:
        The validated plan.
    """
    return ExperimentPlan(
        budget_micro_usd=budget_micro_usd,
        max_calls=max_calls,
        max_elapsed_seconds=max_elapsed_seconds,
        samples=samples,
    )


def _capture() -> CapturedSource:
    """Bind the module's synthetic advert as the one capture every span is proved against.

    Returns:
        The capture, built exactly as the experiment builds it.
    """
    accepted = PrivateInputText.capture(kind="job_text", raw=experiment.SYNTHETIC_ADVERT)
    return CapturedSource.bind(
        source_id=experiment.EXPERIMENT_SNAPSHOT_ID,
        version=1,
        private_input=accepted,
    )


def _valid_answer() -> str:
    """Build one schema-valid `JobAnalystProposal` quoting the synthetic advert exactly.

    Returns:
        The JSON document a mocked provider returns. It carries one explicit requirement whose
        excerpt is the capture's own slice and one labelled inference.
    """
    text = _capture().text.text
    start = text.index(QUOTED_SENTENCE)
    document: dict[str, object] = {
        "schema_version": 1,
        "requirements": [
            {
                "temporary_id": "r1",
                "text": "Python experience is required for the maintained services.",
                "skill": "skill:api-idempotency",
                "mapping_rationale": "The requirement is Python work on maintained services.",
                "basis": "explicit",
                "priority": "essential",
                "spans": [
                    {
                        "start": start,
                        "end": start + len(QUOTED_SENTENCE),
                        "excerpt": QUOTED_SENTENCE,
                    }
                ],
                "basis_note": None,
                "uncertainty": None,
            },
            {
                "temporary_id": "r2",
                "text": "Explain technical trade-offs in writing.",
                "skill": "skill:api-idempotency",
                "mapping_rationale": "The design review duty rests on written communication.",
                "basis": "inferred",
                "priority": "uncertain",
                "spans": [],
                "basis_note": "Implied by the design review duty.",
                "uncertainty": None,
            },
        ],
        "unknowns": [RESPONSE_MARKER],
    }
    return json.dumps(document)


def _request_body(request: httpx.Request) -> Mapping[str, object]:
    """Decode one request body the mocked transport received.

    Args:
        request: Request the gateway sent.

    Returns:
        The decoded Chat Completions body.

    Raises:
        AssertionError: If the body is not a JSON object.
    """
    decoded: object = json.loads(request.content)
    if not isinstance(decoded, dict):
        raise AssertionError("a live request body must be a JSON object")
    return cast("Mapping[str, object]", decoded)


def _first_role(body: Mapping[str, object]) -> str:
    """Return the role of the first message in one request body.

    Args:
        body: Decoded Chat Completions body.

    Returns:
        The role string, or an empty string when the body carries no message.
    """
    messages = body.get("messages")
    if not isinstance(messages, list):
        return ""
    first = cast("list[object]", messages)[0] if messages else None
    if not isinstance(first, dict):
        return ""
    role = cast("Mapping[str, object]", first).get("role")
    return role if isinstance(role, str) else ""


def _completion(content: str, usage: Mapping[str, object] | None) -> httpx.Response:
    """Build one synthetic Chat Completions response.

    Args:
        content: Assistant content; synthetic text only.
        usage: Usage object to report, or `None` for a completion that reports no usage at all.

    Returns:
        A 200 response with the OpenAI-compatible envelope shape.
    """
    body: dict[str, object] = {
        "id": "chatcmpl-synthetic",
        "object": "chat.completion",
        "model": MODEL,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
    }
    if usage is not None:
        body["usage"] = dict(usage)
    return httpx.Response(200, json=body)


def _stream() -> httpx.Response:
    """Build one synthetic Server-Sent Events stream carrying a usage chunk.

    Returns:
        A 200 event-stream response terminated by the documented `[DONE]` sentinel.
    """
    chunks: list[dict[str, object]] = [
        {
            "id": "chatcmpl-synthetic",
            "object": "chat.completion.chunk",
            "model": MODEL,
            "choices": [{"index": 0, "delta": {"content": "ok"}, "finish_reason": None}],
        },
        {
            "id": "chatcmpl-synthetic",
            "object": "chat.completion.chunk",
            "model": MODEL,
            "choices": [],
            "usage": dict(PROBE_USAGE),
        },
    ]
    events = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
    return httpx.Response(
        200,
        content=f"{events}data: [DONE]\n\n".encode(),
        headers={"content-type": "text/event-stream"},
    )


def _probe_response(body: Mapping[str, object]) -> httpx.Response:
    """Answer one capability probe request, accepting every optional feature.

    Args:
        body: Decoded probe request.

    Returns:
        A completion or stream that accepts the feature the probe asked about.
    """
    if body.get("stream") is True:
        return _stream()
    return _completion('{"ok": true}', PROBE_USAGE)


class ProviderDouble:
    """In-memory Deploy transport answering the capability probe and a scripted generation.

    A probe request carries no `system` message; a generation request starts with one. The two are
    told apart by request shape rather than call order, so one case can script a refusal without
    tracking the probe.
    """

    def __init__(self, generation: Callable[[Mapping[str, object]], httpx.Response]) -> None:
        """Configure the scripted generation answer.

        Args:
            generation: Callback that answers one generation request body.
        """
        self._generation = generation
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        """Answer one request as the synthetic provider.

        Args:
            request: Request the gateway sent.

        Returns:
            The synthetic response.
        """
        self.requests.append(request)
        body = _request_body(request)
        if _first_role(body) == "system":
            return self._generation(body)
        return _probe_response(body)

    def generation_requests(self) -> list[httpx.Request]:
        """Return the recorded generation requests, in order.

        Returns:
            Every request whose first message has the `system` role.
        """
        return [
            request for request in self.requests if _first_role(_request_body(request)) == "system"
        ]


def _run(
    database_path: Path,
    provider: ProviderDouble,
    *,
    plan: ExperimentPlan,
    prompt_versions: Sequence[str] = ("v2",),
    reasoning_efforts: Sequence[ReasoningEffort] = ("default",),
    monotonic: Callable[[], float] = _frozen_monotonic,
) -> ExperimentReport:
    """Run one mocked experiment against this test's migrated database.

    Args:
        database_path: Freshly migrated disposable database.
        provider: Mocked provider double answering the probe and generations.
        plan: Approved budget and bounds.
        prompt_versions: Prompt versions the case asks.
        reasoning_efforts: Reasoning policies the case asks.
        monotonic: Monotonic seconds source.

    Returns:
        The receipt.
    """
    return run_experiment(
        database_path,
        config=_config(),
        plan=plan,
        prompt_versions=prompt_versions,
        reasoning_efforts=reasoning_efforts,
        transport=httpx.MockTransport(provider.handler),
        clock=_clock,
        monotonic=monotonic,
    )


# --------------------------------------------------------------------------------------------------
# 1. The cap: the owner's 2 USD approval and a positive call bound.
# --------------------------------------------------------------------------------------------------


def test_the_cap_refuses_more_than_two_usd_and_non_positive_calls() -> None:
    """The plan accepts 2 USD exactly and refuses a larger cap or a call count below one."""
    assert APPROVED_EXPERIMENT_MICRO_USD == 2_000_000
    assert _plan(budget_micro_usd=APPROVED_EXPERIMENT_MICRO_USD).budget_micro_usd == 2_000_000

    with pytest.raises(ExperimentRefusal, match="2,000,000 micro-USD"):
        _plan(budget_micro_usd=APPROVED_EXPERIMENT_MICRO_USD + 1)
    with pytest.raises(ExperimentRefusal, match="positive micro-USD"):
        _plan(budget_micro_usd=0)
    with pytest.raises(ExperimentRefusal, match="positive --max-calls"):
        _plan(max_calls=0)
    with pytest.raises(ExperimentRefusal, match="positive --max-elapsed-seconds"):
        _plan(max_elapsed_seconds=0)
    with pytest.raises(ExperimentRefusal, match="1 to 3 samples"):
        _plan(samples=4)


# --------------------------------------------------------------------------------------------------
# 2. Unknown usage is a conservative charge, never a free call.
# --------------------------------------------------------------------------------------------------


def test_an_unknown_usage_cell_is_charged_the_per_call_ceiling_not_zero(
    migrated_db_path: Path,
) -> None:
    """A validated cell whose completion reported no usage carries the ceiling charge, no cost."""
    provider = ProviderDouble(lambda body: _completion(_valid_answer(), None))
    report = _run(migrated_db_path, provider, plan=_plan())

    assert report.stopped_reason == experiment.RUN_COMPLETED
    assert len(report.cells) == 1
    cell = report.cells[0]
    per_call = price_micro_usd(
        input_tokens=EXPERIMENT_CONTEXT_TOKENS, output_tokens=EXPERIMENT_OUTPUT_TOKENS
    )
    assert cell.validated is True
    assert cell.input_tokens is None
    assert cell.output_tokens is None
    assert cell.cost_micros is None
    assert cell.charged_micros == per_call
    assert cell.charged_micros > 0
    # The ledger recorded the unknown row and charges its ceiling, so the receipt and it agree.
    assert report.spent_micros >= per_call


def test_a_reported_usage_cell_is_priced_from_its_tokens(
    migrated_db_path: Path,
) -> None:
    """A cell whose completion reported tokens is priced at the published rates, not the ceiling."""
    provider = ProviderDouble(lambda body: _completion(_valid_answer(), GENERATION_USAGE))
    report = _run(migrated_db_path, provider, plan=_plan())

    cell = report.cells[0]
    expected = price_micro_usd(input_tokens=800, output_tokens=900)
    assert cell.validated is True
    assert cell.input_tokens == 800
    assert cell.output_tokens == 900
    assert cell.cost_micros == expected
    assert cell.charged_micros == expected
    assert cell.requirements == 2
    assert cell.explicit == 1
    assert cell.inferred == 1
    assert cell.verified_spans == 1
    assert cell.unknowns == 1
    assert cell.error_code is None


# --------------------------------------------------------------------------------------------------
# 3. The bound reasons: budget, call cap and elapsed time are recorded, never silently dropped.
# --------------------------------------------------------------------------------------------------


def test_the_run_stops_at_the_budget_and_records_the_reason(migrated_db_path: Path) -> None:
    """A cap below the plan's worst-case envelope refuses before any call and spends nothing."""
    envelope = 2 * price_micro_usd(
        input_tokens=EXPERIMENT_CONTEXT_TOKENS, output_tokens=EXPERIMENT_OUTPUT_TOKENS
    )
    provider = ProviderDouble(lambda body: _completion(_valid_answer(), GENERATION_USAGE))

    report = _run(migrated_db_path, provider, plan=_plan(budget_micro_usd=envelope - 1))

    assert report.stopped_reason == experiment.RUN_BUDGET_EXHAUSTED
    assert report.cells == ()
    assert report.calls == 0
    assert report.spent_micros == 0
    assert provider.requests == []


def test_the_run_stops_at_the_call_cap_and_records_the_reason(
    migrated_db_path: Path,
) -> None:
    """A plan holding more cells than `--max-calls` admits runs its prefix and reports call_cap."""
    provider = ProviderDouble(lambda body: _completion(_valid_answer(), GENERATION_USAGE))

    report = _run(
        migrated_db_path,
        provider,
        plan=_plan(max_calls=1, samples=3),
        reasoning_efforts=("default",),
        prompt_versions=("v2",),
    )

    assert report.stopped_reason == experiment.RUN_CALL_CAP
    assert len(report.cells) == 1
    assert report.calls == 1
    assert len(provider.generation_requests()) == 1


def test_the_run_stops_at_the_elapsed_cap_and_records_the_reason(
    migrated_db_path: Path,
) -> None:
    """Elapsed time is checked between cells, so one paid cell completes before the bound."""
    provider = ProviderDouble(lambda body: _completion(_valid_answer(), GENERATION_USAGE))

    report = _run(
        migrated_db_path,
        provider,
        plan=_plan(max_calls=3, max_elapsed_seconds=2, samples=3),
        monotonic=_SteppingMonotonic(),
    )

    assert report.stopped_reason == experiment.RUN_ELAPSED_CAP
    assert len(report.cells) == 1


# --------------------------------------------------------------------------------------------------
# 4. A validation refusal is a row, not a crash.
# --------------------------------------------------------------------------------------------------


def test_a_validation_refusal_is_a_row_not_a_crash(migrated_db_path: Path) -> None:
    """A response that fails the schema twice ends as a refused row with its closed code."""
    provider = ProviderDouble(lambda body: _completion('{"requirements": "not-a-list"}', None))

    report = _run(migrated_db_path, provider, plan=_plan())

    assert report.stopped_reason == experiment.RUN_COMPLETED
    assert len(report.cells) == 1
    cell = report.cells[0]
    assert cell.validated is False
    assert cell.error_code == ErrorCode.INVALID_MODEL_OUTPUT.value
    assert cell.requirements == 0
    assert cell.verified_spans == 0
    # The first attempt and its one permitted repair both reached the provider and were charged.
    assert len(provider.generation_requests()) == 2
    assert cell.charged_micros > 0


# --------------------------------------------------------------------------------------------------
# 5. The receipt is closed, sorted and carries no prompt or response text.
# --------------------------------------------------------------------------------------------------


def _outcome(
    *, prompt_version: str, reasoning_effort: str, sample_index: int, charged: int = 10
) -> CellOutcome:
    """Build one synthetic receipt row for the serialisation cases.

    Args:
        prompt_version: Prompt version the row names.
        reasoning_effort: Reasoning policy the row names.
        sample_index: Sample the row names.
        charged: Conservative charge in micro-USD.

    Returns:
        The closed row.
    """
    return CellOutcome(
        prompt_version=prompt_version,
        reasoning_effort=reasoning_effort,
        sample_index=sample_index,
        validated=True,
        requirements=3,
        explicit=2,
        inferred=1,
        verified_spans=2,
        unknowns=1,
        input_tokens=800,
        output_tokens=900,
        cost_micros=10,
        charged_micros=charged,
        latency_ms=1234,
        error_code=None,
    )


def test_the_receipt_is_closed_sorted_and_carries_no_prompt_or_response_text(
    tmp_path: Path,
) -> None:
    """The JSON and Markdown hold closed keys in canonical order and no prompt or response text."""
    cells = (
        _outcome(prompt_version="v6", reasoning_effort="low", sample_index=1),
        _outcome(prompt_version="v2", reasoning_effort="low", sample_index=0),
        _outcome(prompt_version="v2", reasoning_effort="default", sample_index=0),
    )
    report = ExperimentReport(
        approval_micros=APPROVED_EXPERIMENT_MICRO_USD,
        spent_micros=30,
        calls=len(cells),
        cells=cells,
        stopped_reason=experiment.RUN_COMPLETED,
        model=MODEL,
        created_at=CLOCK.isoformat(),
    )

    document = report.as_document()
    assert set(document) == RECEIPT_KEYS
    rows = cast("list[dict[str, object]]", document["cells"])
    assert [set(row) for row in rows] == [set(CELL_KEYS)] * 3
    order = [(row["prompt_version"], row["reasoning_effort"], row["sample_index"]) for row in rows]
    assert order == [
        ("v2", "default", 0),
        ("v2", "low", 0),
        ("v6", "low", 1),
    ]

    json_path, markdown_path = write_receipt(report, tmp_path)
    written_json = json_path.read_text(encoding="utf-8")
    written_markdown = markdown_path.read_text(encoding="utf-8")
    assert json.loads(written_json) == document
    assert written_json.endswith("}\n")
    # Neither the synthetic advert nor a scripted response value can ride a receipt.
    assert experiment.SYNTHETIC_ADVERT.splitlines()[0] not in written_json
    assert QUOTED_SENTENCE not in written_json
    assert RESPONSE_MARKER not in written_json
    assert RESPONSE_MARKER not in written_markdown
    assert "| Prompt | Effort | Sample |" in written_markdown
    assert "## Limitations" in written_markdown
    assert "20 completed samples per arm" in written_markdown


# --------------------------------------------------------------------------------------------------
# 6. The experimental prompts exist, are versioned and are unregistered.
# --------------------------------------------------------------------------------------------------


def test_the_experimental_prompts_are_unregistered_and_versioned() -> None:
    """v5 and v6 exist with their version header and neither is reachable from the scripted tree."""
    manifest = load_prompt_manifest()
    registered = {
        entry.prompt_version for entry in manifest.entries if entry.task == job_analysis.TASK
    }
    # LAR-01 published v3 as the active analyst prompt; v5/v6 stay experimental and unregistered.
    assert registered == {"v1", "v2", "v3"}

    for version in ("v5", "v6"):
        assert version not in registered
        prompt_path = PROMPTS_ROOT / "tasks" / job_analysis.TASK / version / "prompt.md"
        text = prompt_path.read_text(encoding="utf-8")
        assert text.startswith("<!--")
        header = text.split("-->", 1)[0]
        assert "EXPERIMENTAL" in header
        assert f"prompt version {version}" in header
        assert f"`prompt_version`: `{version}`" in text
        assert f"prompt version {version}" in text
        # The scripted gateway resolves responses by exact key, so an unregistered version refuses.
        gateway = ScriptedGateway(prompt_version=version)
        with pytest.raises(MissingFixtureError):
            gateway.generate(
                job_analysis.TASK,
                "synthetic offline context",
                job_analysis.JobAnalystProposal,
                experiment.EXPERIMENT_LIMITS,
            )


def test_the_experiment_context_is_the_product_analyst_context() -> None:
    """The experiment's context block is byte-identical to the engine's own analyst context."""
    capture = _capture()
    seed = load_committed_seed()
    # Read by name so the drift gate uses the engine's renderer without importing a private name.
    renderer: Callable[[CapturedSource, SeedCatalog], str] = getattr(job_analysis, CONTEXT_RENDERER)
    assert experiment.experiment_context(capture, seed) == renderer(capture, seed)


# --------------------------------------------------------------------------------------------------
# 7. No socket, and the credential comes from the environment only.
# --------------------------------------------------------------------------------------------------


def _module_tree() -> ast.Module:
    """Parse this module's source as an AST.

    Returns:
        The parsed module, used to prove what the source imports and reads.
    """
    source = Path(experiment.__file__).read_text(encoding="utf-8")
    return ast.parse(source)


def test_the_module_opens_no_socket_and_reads_the_key_from_the_environment_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Imports open no socket, the credential is an env read, and a refusal stays quiet."""
    tree = _module_tree()
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)
    assert imported & SOCKET_MODULES == set()

    # Every `os.environ` mention is a read: no assignment, deletion or putenv can set a credential.
    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript):
            value = node.value
            assert not (
                isinstance(value, ast.Attribute)
                and value.attr == "environ"
                and isinstance(value.value, ast.Name)
                and value.value.id == "os"
            ), "the module must not subscript os.environ"
        if isinstance(node, ast.Call):
            function = node.func
            if isinstance(function, ast.Attribute) and function.attr in {"putenv"}:
                raise AssertionError("the module must not set an environment variable")

    monkeypatch.delenv("DEPLOY_API_KEY", raising=False)
    monkeypatch.delenv("ROLEWARD_LLM_API_KEY", raising=False)
    database = tmp_path / "missing.sqlite3"
    refused = experiment.main(["--db", str(database), "--approve-live-spend"])
    captured = capsys.readouterr()
    assert refused == experiment.EXIT_REFUSED
    assert "no provider credential is exported" in captured.err
    assert captured.out == ""

    monkeypatch.setenv("DEPLOY_API_KEY", CREDENTIAL)
    held = experiment.main(["--db", str(database), "--approve-live-spend"])
    captured = capsys.readouterr()
    assert held == experiment.EXIT_REFUSED
    assert "freshly migrated disposable database" in captured.err
    assert CREDENTIAL not in captured.out + captured.err

    # Without the explicit approval, the command refuses before it builds a gateway at all.
    refused_approval = experiment.main(["--db", str(database)])
    assert refused_approval == experiment.EXIT_REFUSED
    assert "--approve-live-spend" in capsys.readouterr().err
