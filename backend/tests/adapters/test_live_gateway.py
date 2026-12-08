"""Mocked-transport tests for the Deploy live gateway: probe, request shape, usage and redaction.

The live adapter is the one place the engine can spend the owner's money, so these tests keep it
offline and prove the properties ADR-013 and D-19 require without a provider: the capability probe
measures each compatibility fact instead of assuming it, `generate` refuses to run before that
probe, the request carries the pinned prompt and the caller's bounded `max_tokens`, usage is
extracted and unknown figures stay unknown, one bounded retry happens only where it is safe, and no
key, prompt or response text reaches an error, a traceback or a log record.

Every request is answered by an in-memory `httpx.MockTransport`. The suite's autouse network guard
stays enabled: no socket is opened, no provider is contacted and no real account, credential, CV or
job advert is used.
"""

from __future__ import annotations

import json
import logging
import traceback
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
from pydantic import SecretStr

from roleward.adapters.llm import inference_diagnostics, live
from roleward.adapters.llm.capabilities import LiveProbeRecord
from roleward.adapters.llm.inference_diagnostics import (
    DiagnosticRequest,
    ReasoningProfile,
    StreamingDiagnosticGateway,
)
from roleward.adapters.llm.live import (
    MAX_LIVE_RETRIES,
    PROBE_MAX_OUTPUT_TOKENS,
    REPAIR_INSTRUCTIONS,
    BudgetCheck,
    LiveFailureKind,
    LiveGateway,
    LiveProviderError,
    ProbeOnFirstCall,
    ProviderUsage,
    RepairCategory,
)
from roleward.adapters.llm.scripted import MissingFixtureError
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import Usage
from roleward.engine.ports.model_gateway import (
    MAX_EXTRACTION_OUTPUT_TOKENS,
    MAX_SCHEMA_REPAIRS,
    GenerationLimits,
    ModelGatewayError,
)
from roleward.engine.runtime import job_analysis

#: Synthetic endpoint and model; neither is the owner's account or a reachable host.
LIVE_BASE_URL: Final[str] = "https://deploy.test/api/v1"
LIVE_MODEL: Final[str] = "synthetic/model-v1"

#: A synthetic credential planted so a test can prove it never leaves the request header.
SYNTHETIC_CREDENTIAL: Final[str] = "synthetic-credential-not-a-real-key"

#: Marker planted in provider error bodies and in untrusted content to prove redaction.
REDACTION_MARKER: Final[str] = "ROLEWARD_LIVE_REDACTION_MARKER_9a3d"

#: Marker planted in a refused model response to prove the repair path never echoes it.
REPAIR_MARKER: Final[str] = "ROLEWARD_REPAIR_MARKER_6f21"

#: Synthetic prompt text written into a throwaway prompt tree.
SYNTHETIC_PROMPT: Final[str] = "Synthetic live prompt: return exactly one JSON object."

#: Synthetic engine context. It is data, never an instruction this adapter obeys.
SYNTHETIC_CONTEXT: Final[str] = "Synthetic learner context with no real person or account."

#: Budget most tests use. The output ceiling is far below Deploy's documented 16,384.
LIMITS = GenerationLimits(max_output_tokens=256, max_context_tokens=2048)

#: Usage a mocked completion reports when it reports one.
REPORTED_USAGE: Final[Mapping[str, object]] = {
    "prompt_tokens": 11,
    "completion_tokens": 7,
    "total_tokens": 18,
    "prompt_tokens_details": {"cached_tokens": 3},
}

#: A minimal `JobAnalystProposal` document, shaped as the committed analyst response's first item.
JOB_ANALYSIS_ANSWER: Final[str] = json.dumps(
    {
        "requirements": [
            {
                "temporary_id": "r1",
                "text": "Design reliable HTTP APIs that other teams can depend on.",
                "skill": "skill:rest-resource-modelling",
                "mapping_rationale": (
                    "The duty is to design the HTTP APIs other teams depend on, which is "
                    "choosing addressable resources whose methods carry HTTP's own safety and "
                    "repeatability."
                ),
                "basis": "explicit",
                "priority": "uncertain",
                "spans": [
                    {
                        "start": 0,
                        "end": 57,
                        "excerpt": "Design reliable HTTP APIs that other teams can depend on.",
                    }
                ],
            }
        ],
        "unknowns": [],
    }
)


class LiveProbeProposal(StrictModel):
    """Synthetic strict output model the mocked generation responses satisfy."""

    headline: str
    items: tuple[str, ...]


def _completion_response(
    content: str,
    *,
    model: str = LIVE_MODEL,
    usage: bool = True,
) -> httpx.Response:
    """Build one synthetic Chat Completions response body.

    Args:
        content: Assistant message content. Synthetic test text only.
        model: Model identifier the mocked provider reports.
        usage: Whether the response carries the usage object.

    Returns:
        A 200 response whose body has the OpenAI-compatible envelope shape.
    """
    body: dict[str, object] = {
        "id": "chatcmpl-synthetic",
        "object": "chat.completion",
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
    }
    if usage:
        body["usage"] = dict(REPORTED_USAGE)
    return httpx.Response(200, json=body)


def _stream_response(*, usage: bool, model: str = LIVE_MODEL) -> httpx.Response:
    """Build one synthetic Server-Sent Events stream for the streaming probe.

    Args:
        usage: Whether the stream ends with a usage chunk.
        model: Model identifier the mocked provider reports.

    Returns:
        A 200 event-stream response terminated by the documented `[DONE]` sentinel.
    """
    chunks: list[dict[str, object]] = [
        {
            "id": "chatcmpl-synthetic",
            "object": "chat.completion.chunk",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "delta": {"content": "ok"},
                    "finish_reason": None,
                }
            ],
        }
    ]
    if usage:
        chunks.append(
            {
                "id": "chatcmpl-synthetic",
                "object": "chat.completion.chunk",
                "model": model,
                "choices": [],
                "usage": {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6},
            }
        )
    events = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
    return httpx.Response(
        200,
        content=f"{events}data: [DONE]\n\n".encode(),
        headers={"content-type": "text/event-stream"},
    )


def _request_document(request: httpx.Request) -> dict[str, object]:
    """Read one recorded request body as a JSON object.

    Args:
        request: Request the mocked transport received.

    Returns:
        The decoded body.

    Raises:
        AssertionError: If the body is not a JSON object, which would mean the adapter sent
            something other than a Chat Completions request.
    """
    decoded: object = json.loads(request.content)
    if not isinstance(decoded, dict):
        raise AssertionError("a live request body must be a JSON object")
    return cast("dict[str, object]", decoded)


def _message_roles(body: Mapping[str, object]) -> list[str]:
    """Return the role of every message in one request body.

    Args:
        body: Decoded Chat Completions body.

    Returns:
        One role string per message, in request order.
    """
    messages = body.get("messages")
    if not isinstance(messages, list):
        raise AssertionError("a live request body must carry a messages list")
    roles: list[str] = []
    for item in cast("list[object]", messages):
        if not isinstance(item, dict):
            raise AssertionError("a live request message must be a JSON object")
        role = cast("dict[str, object]", item).get("role")
        roles.append(role if isinstance(role, str) else "")
    return roles


def _first_message(body: Mapping[str, object]) -> Mapping[str, object]:
    """Return the first message of one request body.

    Args:
        body: Decoded Chat Completions body.

    Returns:
        The first message as a mapping.
    """
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise AssertionError("a live request body must carry at least one message")
    first = cast("list[object]", messages)[0]
    if not isinstance(first, dict):
        raise AssertionError("a live request message must be a JSON object")
    return cast("dict[str, object]", first)


class DeployDouble:
    """In-memory Deploy transport that answers probe calls and scripted generations.

    Probe requests are recognised by their small completion budget, so a test can enable or refuse
    one compatibility feature without tracking call order. Generation requests consume a queue,
    which lets a repair test hand back one invalid response and then one valid response.
    """

    def __init__(
        self,
        *,
        json_mode: bool = True,
        json_answer: str = '{"ok": true}',
        streaming: bool = True,
        stream_usage: bool = True,
        stream_options_supported: bool = True,
        developer_role: bool = True,
        reasoning_effort: bool = True,
        model: str = LIVE_MODEL,
        probe_usage: bool = True,
        generation: Sequence[httpx.Response] = (),
        generation_usage: bool = True,
    ) -> None:
        """Configure the synthetic provider's accepted features and scripted answers.

        Args:
            json_mode: Whether a JSON-object response format is accepted.
            json_answer: Content returned for an accepted JSON-mode probe.
            streaming: Whether a `stream` request returns stream events.
            stream_usage: Whether a stream honours `stream_options.include_usage`.
            stream_options_supported: Whether the `stream_options` field is accepted at all.
            developer_role: Whether a `developer` message role is accepted.
            reasoning_effort: Whether the `reasoning_effort` field is accepted.
            model: Model identifier the mocked provider reports.
            probe_usage: Whether probe completions report usage.
            generation: Scripted generation responses, consumed in order.
            generation_usage: Whether a default generation response reports usage.
        """
        self.requests: list[httpx.Request] = []
        self._json_mode = json_mode
        self._json_answer = json_answer
        self._streaming = streaming
        self._stream_usage = stream_usage
        self._stream_options_supported = stream_options_supported
        self._developer_role = developer_role
        self._reasoning_effort = reasoning_effort
        self._model = model
        self._probe_usage = probe_usage
        self._generation = list(generation)
        self._generation_usage = generation_usage
        self.generation_status: int | None = None
        self.generation_body: str = ""
        self.generation_error: Exception | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        """Answer one request as the synthetic provider.

        Args:
            request: Request the gateway sent.

        Returns:
            The synthetic response.

        Raises:
            Exception: The configured generation transport failure, when one is set.
        """
        self.requests.append(request)
        body = _request_document(request)
        if body.get("max_tokens") == PROBE_MAX_OUTPUT_TOKENS:
            return self._probe_response(body)
        return self._generation_response()

    def generation_requests(self) -> list[httpx.Request]:
        """Return the requests that were not probe calls.

        Returns:
            The recorded generation requests, in order.
        """
        return [
            request
            for request in self.requests
            if _request_document(request).get("max_tokens") != PROBE_MAX_OUTPUT_TOKENS
        ]

    def _probe_response(self, body: Mapping[str, object]) -> httpx.Response:
        """Answer one compatibility probe request.

        Args:
            body: Decoded probe request.

        Returns:
            The acceptance or refusal for that feature.
        """
        if body.get("stream") is True:
            if not self._streaming:
                return httpx.Response(400, json={"error": {"message": "synthetic refusal"}})
            if "stream_options" in body and not self._stream_options_supported:
                return httpx.Response(400, json={"error": {"message": "synthetic refusal"}})
            if "stream_options" in body:
                return _stream_response(usage=self._stream_usage, model=self._model)
            return _stream_response(usage=False, model=self._model)
        if body.get("reasoning_effort") is not None:
            if not self._reasoning_effort:
                return httpx.Response(400, json={"error": {"message": "synthetic refusal"}})
            return _completion_response(
                self._json_answer, model=self._model, usage=self._probe_usage
            )
        if _message_roles(body)[0] == "developer":
            if not self._developer_role:
                return httpx.Response(400, json={"error": {"message": "synthetic refusal"}})
            return _completion_response(
                self._json_answer, model=self._model, usage=self._probe_usage
            )
        if "response_format" in body:
            if not self._json_mode:
                return httpx.Response(400, json={"error": {"message": "synthetic refusal"}})
            return _completion_response(
                self._json_answer, model=self._model, usage=self._probe_usage
            )
        return _completion_response(self._json_answer, model=self._model, usage=self._probe_usage)

    def _generation_response(self) -> httpx.Response:
        """Answer one generation request from the scripted queue.

        Returns:
            The next scripted response.

        Raises:
            Exception: The configured generation transport failure, when one is set.
            AssertionError: If no scripted response remains, which would make a test's expectation
                about the number of calls explicit.
        """
        if self.generation_error is not None:
            raise self.generation_error
        if self.generation_status is not None:
            return httpx.Response(self.generation_status, text=self.generation_body)
        if not self._generation:
            raise AssertionError("no scripted generation response remains")
        return self._generation.pop(0)


def _gateway(
    double: DeployDouble,
    *,
    prompts_root: Path,
    prompt_version: str = "v1",
    max_retries: int = MAX_LIVE_RETRIES,
    before_call: BudgetCheck | None = None,
    on_usage: list[ProviderUsage] | None = None,
) -> LiveGateway:
    """Build one live gateway over a synthetic prompt tree and the mocked transport.

    Args:
        double: Synthetic provider handling every request.
        prompts_root: Throwaway prompt tree, usually `tmp_path`.
        prompt_version: Pinned prompt version directory.
        max_retries: Transport retry bound; one is the documented maximum.
        before_call: Optional budget-check callable invoked before every attempt.
        on_usage: Optional list that receives every completion's usage.

    Returns:
        A gateway that contacts only the mocked transport.
    """
    return LiveGateway(
        base_url=LIVE_BASE_URL,
        model=LIVE_MODEL,
        api_key=SecretStr(SYNTHETIC_CREDENTIAL),
        timeout_seconds=5,
        max_retries=max_retries,
        transport=httpx.MockTransport(double.handler),
        prompts_root=prompts_root,
        prompt_version=prompt_version,
        before_call=before_call,
        on_usage=(on_usage.append if on_usage is not None else None),
    )


def _write_prompt(prompts_root: Path, task: str, *, text: str = SYNTHETIC_PROMPT) -> None:
    """Write one versioned prompt asset into a throwaway prompt tree.

    Args:
        prompts_root: Prompt tree root.
        task: Task slug directory.
        text: Prompt text.
    """
    task_directory = prompts_root / "tasks" / task / "v1"
    task_directory.mkdir(parents=True, exist_ok=True)
    (task_directory / "prompt.md").write_text(text, encoding="utf-8")


def _probed_gateway(
    double: DeployDouble,
    prompts_root: Path,
    *,
    on_usage: list[ProviderUsage] | None = None,
) -> LiveGateway:
    """Build a gateway and run the probe so generation tests start from a measured backend.

    Args:
        double: Synthetic provider handling every request.
        prompts_root: Throwaway prompt tree.
        on_usage: Optional list that receives every completion's usage.

    Returns:
        The probed gateway.
    """
    gateway = _gateway(double, prompts_root=prompts_root, on_usage=on_usage)
    gateway.probe()
    return gateway


def test_declared_capabilities_claim_nothing_before_the_probe(tmp_path: Path) -> None:
    """Keep unprobed features false and disclose the owner-approved ADR-013 ceiling.

    The 2026-12-06 live call verified that Deploy accepts this request limit.
    """
    double = DeployDouble()
    gateway = _gateway(double, prompts_root=tmp_path)

    capabilities = gateway.capabilities()

    assert capabilities.probed is False
    assert capabilities.provider == "deploy"
    assert capabilities.model == LIVE_MODEL
    assert capabilities.supports_streaming is False
    assert capabilities.supports_json_mode is False
    assert capabilities.reports_token_usage is False
    assert capabilities.context_window_tokens == 1_000_000
    assert capabilities.max_output_tokens == 65_536
    assert double.requests == []


def test_probe_records_every_measured_compatibility_fact(tmp_path: Path) -> None:
    """D-19: JSON mode, usage fields, streaming, role, effort and max_tokens are all measured."""
    double = DeployDouble(
        json_mode=True,
        streaming=True,
        stream_usage=True,
        developer_role=True,
        reasoning_effort=True,
    )
    gateway = _gateway(double, prompts_root=tmp_path)

    record = gateway.probe()

    assert record.model == LIVE_MODEL
    assert record.supports_json_mode is True
    assert record.supports_streaming is True
    assert record.reports_stream_usage is True
    assert record.supports_developer_role is True
    assert record.supports_reasoning_effort is True
    assert record.supports_max_tokens is True
    assert record.reports_token_usage is True
    assert record.reports_cached_input_tokens is True
    assert record.findings == ()
    assert record.usage.input_tokens == 49
    assert record.usage.output_tokens == 29
    assert record.usage.cost is None
    assert record.usage.unknown is True
    assert len(double.requests) == 5
    capabilities = gateway.capabilities()
    assert capabilities.probed is True
    assert capabilities.supports_json_mode is True
    assert capabilities.supports_streaming is True
    assert capabilities.reports_token_usage is True
    # The measurement is cached: a second probe would only spend more money.
    assert gateway.probe() == record
    assert len(double.requests) == 5


def test_deploy_deepseek_avoids_native_json_mode_and_validates_its_reply(tmp_path: Path) -> None:
    """A native JSON probe would abort the Deploy DeepSeek path with HTTP 500."""
    model = "deepseek-ai/deepseek-v4.1-flash-1017"
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble(
        model=model,
        generation=[
            _completion_response('{"headline": "synthetic", "items": ["json-object"]}', model=model)
        ],
    )

    def fail_unsupported_features(request: httpx.Request) -> httpx.Response:
        """Reproduce the 500 for the optional native format and reject the developer role."""
        body = _request_document(request)
        if "response_format" in body:
            return httpx.Response(500)
        return double.handler(request)

    gateway = LiveGateway(
        base_url="https://api-cdn.deploy.com/api/v1",
        model=model,
        api_key=SecretStr(SYNTHETIC_CREDENTIAL),
        timeout_seconds=5,
        max_retries=0,
        transport=httpx.MockTransport(fail_unsupported_features),
        prompts_root=tmp_path,
    )

    measurement = gateway.probe()
    result = gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert result.output.items == ("json-object",)
    assert result.repairs == 0
    assert measurement.supports_max_tokens
    assert not measurement.supports_json_mode
    assert not measurement.supports_developer_role
    assert all("response_format" not in _request_document(request) for request in double.requests)


def test_stream_options_refusal_still_measures_streaming_and_keeps_usage_unknown(
    tmp_path: Path,
) -> None:
    """A refused `stream_options` does not hide streaming support, and its usage stays unknown."""
    double = DeployDouble(stream_options_supported=False)
    gateway = _gateway(double, prompts_root=tmp_path)

    record = gateway.probe()

    assert record.supports_streaming is True
    assert record.reports_stream_usage is False
    assert record.reports_token_usage is True
    assert "stream_usage_unreported" in {finding.value for finding in record.findings}
    assert record.usage.input_tokens is None
    assert record.usage.output_tokens is None
    assert record.usage.unknown is True
    assert len(double.requests) == 6


def test_probe_records_deploy_compatibility_rejections_as_findings(tmp_path: Path) -> None:
    """A refused optional feature is a recorded finding and the request shape omits it."""
    double = DeployDouble(
        json_mode=False,
        streaming=False,
        developer_role=False,
        reasoning_effort=False,
    )
    gateway = _gateway(double, prompts_root=tmp_path)

    record = gateway.probe()

    assert record.supports_json_mode is False
    assert record.supports_streaming is False
    assert record.supports_developer_role is False
    assert record.supports_reasoning_effort is False
    assert record.supports_max_tokens is True
    assert record.reports_cached_input_tokens is True
    assert [finding.value for finding in record.findings] == [
        "json_mode_unsupported",
        "streaming_unsupported",
        "developer_role_unsupported",
        "reasoning_effort_unsupported",
    ]


def test_generate_refuses_to_run_before_the_probe(tmp_path: Path) -> None:
    """ADR-013: no live call may rest on a documented compatibility note that was never tested."""
    double = DeployDouble()
    gateway = _gateway(double, prompts_root=tmp_path)
    _write_prompt(tmp_path, "contract-probe")

    with pytest.raises(LiveProviderError) as caught:
        gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert caught.value.kind is LiveFailureKind.UNPROBED
    assert caught.value.code is ErrorCode.PROVIDER_UNAVAILABLE
    assert caught.value.status is None
    assert caught.value.retryable is False
    assert double.requests == []


def test_generate_sends_the_probed_request_shape_and_extracts_usage(tmp_path: Path) -> None:
    """The request carries the pinned prompt, the bounded max_tokens and the measured JSON mode."""
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble(
        json_mode=True,
        developer_role=False,
        reasoning_effort=False,
        generation=[_completion_response('{"headline": "synthetic", "items": ["json-object"]}')],
    )
    recorded_usage: list[ProviderUsage] = []
    gateway = _probed_gateway(double, tmp_path, on_usage=recorded_usage)
    recorded_usage.clear()

    result = gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert result.output.headline == "synthetic"
    assert result.output.items == ("json-object",)
    assert result.prompt_version == "v1"
    assert result.model_version == LIVE_MODEL
    assert result.repairs == 0
    assert result.usage == Usage(
        input_tokens=11,
        output_tokens=7,
        cost=None,
        unknown=True,
    )
    assert len(recorded_usage) == 1
    assert recorded_usage[0].cached_input_tokens == 3
    generation_request = double.generation_requests()[0]
    body = _request_document(generation_request)
    assert generation_request.url == f"{LIVE_BASE_URL}/chat/completions"
    assert generation_request.headers["authorization"] == f"Bearer {SYNTHETIC_CREDENTIAL}"
    assert body["model"] == LIVE_MODEL
    assert body["max_tokens"] == 256
    assert _message_roles(body) == ["system", "user"]
    assert _first_message(body)["content"] == SYNTHETIC_PROMPT
    assert body["response_format"] == {"type": "json_object"}
    assert "stream" not in body
    assert "reasoning_effort" not in body
    assert SYNTHETIC_CREDENTIAL.encode() not in generation_request.content


def test_generate_omits_features_the_probe_recorded_as_unsupported(tmp_path: Path) -> None:
    """No silent fallback: the request shape follows the measurement and the finding is recorded."""
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble(
        json_mode=False,
        streaming=False,
        developer_role=False,
        reasoning_effort=False,
        generation=[_completion_response('{"headline": "synthetic", "items": ["json-object"]}')],
    )
    gateway = _probed_gateway(double, tmp_path)

    result = gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert result.output.headline == "synthetic"
    body = _request_document(double.generation_requests()[0])
    assert "response_format" not in body
    assert _message_roles(body) == ["system", "user"]
    assert "reasoning_effort" not in body


def test_absent_usage_is_unknown_and_never_zero(tmp_path: Path) -> None:
    """T30: a completion with no usage produces null figures with unknown, never zeros."""
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble(
        probe_usage=False,
        generation=[_completion_response('{"headline": "synthetic", "items": []}', usage=False)],
    )
    gateway = _probed_gateway(double, tmp_path)

    result = gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert result.usage == Usage(unknown=True)
    assert result.usage.input_tokens is None
    assert result.usage.output_tokens is None
    assert result.usage.cost is None


def test_provider_failure_is_redacted_to_a_code_status_and_kind(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A provider error body, the key, the prompt and the context never reach a readable surface."""
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble()
    gateway = _probed_gateway(double, tmp_path)
    double.generation_status = 401
    double.generation_body = f"provider detail {REDACTION_MARKER}"
    context = f"untrusted context {REDACTION_MARKER}"

    with caplog.at_level(logging.DEBUG, logger="roleward.adapters.llm.live"):
        with pytest.raises(LiveProviderError) as caught:
            gateway.generate("contract-probe", context, LiveProbeProposal, LIMITS)

    error = caught.value
    rendered_traceback = "".join(traceback.format_exception(error))
    assert error.code is ErrorCode.PROVIDER_UNAVAILABLE
    assert error.kind is LiveFailureKind.AUTHENTICATION
    assert error.status == 401
    assert error.retryable is False
    assert REDACTION_MARKER not in str(error)
    assert REDACTION_MARKER not in repr(error)
    assert REDACTION_MARKER not in rendered_traceback
    assert all(REDACTION_MARKER not in value for value in map(str, error.details.values()))
    assert caplog.records
    assert all(REDACTION_MARKER not in record.getMessage() for record in caplog.records)
    assert all(SYNTHETIC_CREDENTIAL not in record.getMessage() for record in caplog.records)
    assert SYNTHETIC_CREDENTIAL not in str(error)
    assert SYNTHETIC_CREDENTIAL not in rendered_traceback
    assert len(double.generation_requests()) == 1


def test_rate_limit_is_retried_once_then_reported_as_terminal(tmp_path: Path) -> None:
    """A 429 is refused before processing, so one retry is safe and the final failure is final."""
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble()
    gateway = _probed_gateway(double, tmp_path)
    double.generation_status = 429

    with pytest.raises(LiveProviderError) as caught:
        gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert caught.value.kind is LiveFailureKind.RATE_LIMITED
    assert caught.value.status == 429
    assert caught.value.retryable is False
    assert len(double.generation_requests()) == 2


def test_server_error_without_a_budget_check_is_not_retried(tmp_path: Path) -> None:
    """A 5xx may have been billed, so without a fresh budget check it is never repeated."""
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble()
    gateway = _probed_gateway(double, tmp_path)
    double.generation_status = 500

    with pytest.raises(LiveProviderError) as caught:
        gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert caught.value.kind is LiveFailureKind.SERVER_ERROR
    assert caught.value.status == 500
    assert caught.value.retryable is False
    assert len(double.generation_requests()) == 1


def test_server_error_is_retried_after_a_fresh_budget_check(tmp_path: Path) -> None:
    """With the ledger seam present, a possibly-billed failure is retried after a fresh check."""
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble(
        generation=[
            httpx.Response(500, text=f"provider detail {REDACTION_MARKER}"),
            _completion_response('{"headline": "synthetic", "items": ["repaired"]}'),
        ]
    )

    def check() -> None:
        """Record one budget check without refusing the call."""
        checks.append(True)

    checks: list[bool] = []
    gateway = LiveGateway(
        base_url=LIVE_BASE_URL,
        model=LIVE_MODEL,
        api_key=SecretStr(SYNTHETIC_CREDENTIAL),
        timeout_seconds=5,
        max_retries=1,
        transport=httpx.MockTransport(double.handler),
        prompts_root=tmp_path,
        before_call=check,
    )
    gateway.probe()
    checks.clear()

    result = gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert result.output.items == ("repaired",)
    assert len(double.generation_requests()) == 2
    assert len(checks) == 2


def test_read_timeout_without_a_budget_check_is_not_retried(tmp_path: Path) -> None:
    """A read timeout may already have been billed, so it is not repeated without a check."""
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble()
    gateway = _probed_gateway(double, tmp_path)
    double.generation_error = httpx.ReadTimeout("synthetic timeout")

    with pytest.raises(LiveProviderError) as caught:
        gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert caught.value.kind is LiveFailureKind.TIMEOUT
    assert caught.value.status is None
    assert caught.value.retryable is False
    assert len(double.generation_requests()) == 1


def test_connect_error_is_retried_once_without_a_budget_check(tmp_path: Path) -> None:
    """A connection that never reached the provider cannot be billed, so one retry is safe."""
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble()
    gateway = _probed_gateway(double, tmp_path)
    double.generation_error = httpx.ConnectError("synthetic connection failure")

    with pytest.raises(LiveProviderError) as caught:
        gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert caught.value.kind is LiveFailureKind.CONNECTION
    assert caught.value.retryable is False
    assert len(double.generation_requests()) == 2


def test_malformed_provider_body_is_a_typed_failure_without_echoed_text(tmp_path: Path) -> None:
    """A 2xx body that is not a Chat Completions object fails typed, without its text."""
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble(generation=[httpx.Response(200, text=f"not-json {REDACTION_MARKER}")])
    gateway = _probed_gateway(double, tmp_path)

    with pytest.raises(LiveProviderError) as caught:
        gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert caught.value.kind is LiveFailureKind.MALFORMED_RESPONSE
    assert caught.value.status == 200
    assert caught.value.retryable is False
    assert REDACTION_MARKER not in str(caught.value)
    assert len(double.generation_requests()) == 1


def test_a_malformed_completion_carries_its_shape_without_its_text(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A refused 2xx body reports its envelope shape, and no content, in the diagnostic."""
    _write_prompt(tmp_path, "contract-probe")
    body: dict[str, object] = {
        "id": "chatcmpl-synthetic",
        "object": "chat.completion",
        "model": LIVE_MODEL,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": None},
                "finish_reason": "length",
            }
        ],
        "usage": dict(REPORTED_USAGE),
        f"note_for_{REDACTION_MARKER}": "unexpected provider text",
    }
    double = DeployDouble(generation=[httpx.Response(200, json=body)])
    gateway = _probed_gateway(double, tmp_path)

    with caplog.at_level(logging.DEBUG, logger="roleward.adapters.llm.live"):
        with pytest.raises(LiveProviderError) as caught:
            gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    shape = caught.value.malformed_shape
    assert shape is not None
    assert shape.body_is_json is True
    assert shape.choices_length == 1
    assert shape.choice_keys == ("finish_reason", "index", "message")
    assert shape.message_keys == ("content", "role")
    assert shape.content_python_type == "NoneType"
    assert shape.content_length is None
    assert shape.content_part_count is None
    assert shape.finish_reason == "length"
    # The unexpected non-token key is counted but never printed, and no body text is attached.
    assert shape.top_level_key_count == 6
    assert REDACTION_MARKER not in repr(shape)
    assert REDACTION_MARKER not in str(caught.value)
    assert all(REDACTION_MARKER not in record.getMessage() for record in caplog.records)


def test_invalid_json_is_repaired_once_and_both_calls_are_recorded(tmp_path: Path) -> None:
    """ADR-005: one bounded repair, with the invalid call's usage still recorded."""
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble(
        generation=[
            _completion_response(f"not-json {REDACTION_MARKER}"),
            _completion_response('{"headline": "synthetic", "items": ["repaired"]}'),
        ]
    )
    gateway = _probed_gateway(double, tmp_path)

    result = gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert result.repairs == 1
    assert result.output.items == ("repaired",)
    assert result.usage.input_tokens == 22
    assert result.usage.output_tokens == 14
    requests = double.generation_requests()
    assert len(requests) == 2
    repair_body = _request_document(requests[1])
    assert _message_roles(repair_body) == ["system", "user", "assistant", "user"]
    repair_message = cast("list[object]", repair_body["messages"])[-1]
    assert isinstance(repair_message, dict)
    assert (
        cast("dict[str, object]", repair_message)["content"]
        == (REPAIR_INSTRUCTIONS[RepairCategory.MALFORMED_JSON])
    )


def test_two_invalid_responses_raise_invalid_model_output_without_a_third_call(
    tmp_path: Path,
) -> None:
    """T14: both permitted responses fail, so the port's invalid-output failure is raised."""
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble(
        generation=[
            _completion_response("not-json"),
            _completion_response('{"unexpected": "shape"}'),
        ]
    )
    gateway = _probed_gateway(double, tmp_path)

    with pytest.raises(ModelGatewayError) as caught:
        gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    error = caught.value
    assert error.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert error.retryable is False
    assert dict(error.details) == {
        "task": "contract-probe",
        "prompt_version": "v1",
        "output_schema": "LiveProbeProposal",
        "attempts": 2,
        "failure_kind": "schema",
    }
    assert len(double.generation_requests()) == 2


def test_no_repair_is_attempted_when_the_budget_forbids_it(tmp_path: Path) -> None:
    """`max_repairs=0` stops after the first invalid response even though a repair is possible."""
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble(generation=[_completion_response("not-json")])
    gateway = _probed_gateway(double, tmp_path)
    no_repair = GenerationLimits(max_output_tokens=256, max_context_tokens=2048, max_repairs=0)

    with pytest.raises(ModelGatewayError) as caught:
        gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, no_repair)

    assert caught.value.details["attempts"] == 1
    assert len(double.generation_requests()) == 1


def test_model_mismatch_is_a_finding_and_a_stop(tmp_path: Path) -> None:
    """D-19: a provider answering for another model stops live work instead of being accepted."""
    double = DeployDouble(model="synthetic/other-model")
    gateway = _gateway(double, prompts_root=tmp_path)

    with pytest.raises(LiveProviderError) as caught:
        gateway.probe()

    assert caught.value.kind is LiveFailureKind.MODEL_MISMATCH
    assert caught.value.status is None
    assert "synthetic/other-model" in str(caught.value)
    assert LIVE_MODEL in str(caught.value)


def test_missing_prompt_asset_is_a_setup_defect_not_model_output(tmp_path: Path) -> None:
    """A live deployment without its pinned prompt asset fails loudly and contacts nothing."""
    double = DeployDouble()
    gateway = _probed_gateway(double, tmp_path)

    with pytest.raises(MissingFixtureError) as caught:
        gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert "missing live prompt asset" in str(caught.value)
    assert len(double.generation_requests()) == 0


def test_engine_ceiling_is_admitted_by_the_live_gateway(tmp_path: Path) -> None:
    """ADR-013 sets the engine's ceiling above Engine Spec §4.4 for billed reasoning.

    The normal live gateway must send that ceiling unchanged to Deploy.
    """
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble(
        generation=[_completion_response('{"headline": "synthetic", "items": ["json-object"]}')],
    )
    gateway = _probed_gateway(double, tmp_path)
    limits = GenerationLimits(
        max_output_tokens=MAX_EXTRACTION_OUTPUT_TOKENS, max_context_tokens=2048
    )

    gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, limits)

    assert MAX_EXTRACTION_OUTPUT_TOKENS == 65_536
    assert _request_document(double.generation_requests()[0])["max_tokens"] == 65_536


def test_max_output_tokens_above_the_documented_ceiling_is_refused(tmp_path: Path) -> None:
    """Refuse a caller above the ADR-013 ceiling before it incurs spend.

    The 2026-12-06 measurement established request acceptance at the ceiling.
    """
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble()
    gateway = _probed_gateway(double, tmp_path)
    oversized = GenerationLimits(
        max_output_tokens=MAX_EXTRACTION_OUTPUT_TOKENS + 1, max_context_tokens=2048
    )

    with pytest.raises(ValueError, match="documented"):
        gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, oversized)

    assert len(double.generation_requests()) == 0


def test_stream_replays_the_validated_answer_and_close_leaves_a_draft(tmp_path: Path) -> None:
    """D-14: provisional deltas are followed by one terminal result, and close omits it."""
    _write_prompt(tmp_path, "tutor")
    answer = "Synthetic tutor answer that is long enough to need more than one provisional chunk."
    double = DeployDouble(
        generation=[
            _completion_response(json.dumps({"answer_text": answer, "claim_citations": []})),
            _completion_response(json.dumps({"answer_text": answer, "claim_citations": []})),
        ]
    )
    gateway = _probed_gateway(double, tmp_path)

    events = list(gateway.stream("tutor", SYNTHETIC_CONTEXT, LIMITS))

    assert events
    terminal = events[-1]
    assert terminal.kind == "result"
    assert "".join(event.text for event in events if event.kind == "text_delta") == answer
    stream = gateway.stream("tutor", SYNTHETIC_CONTEXT, LIMITS)
    iterator = iter(stream)
    first = next(iterator)
    assert first.kind == "text_delta"
    stream.close()
    assert list(iterator) == []


def test_stream_names_the_one_task_it_can_stream(tmp_path: Path) -> None:
    """Only the tutor has a streamed result the runtime can validate."""
    _write_prompt(tmp_path, "planner")
    gateway = _probed_gateway(DeployDouble(), tmp_path)

    with pytest.raises(NotImplementedError, match="tutor"):
        gateway.stream("planner", SYNTHETIC_CONTEXT, LIMITS)


def test_constructor_rejects_an_unsafe_endpoint_or_bound(tmp_path: Path) -> None:
    """A credential in the URL, a non-http scheme or an unbounded retry is refused at startup."""
    with pytest.raises(ValueError, match="absolute"):
        LiveGateway(
            base_url="ftp://deploy.test/api/v1",
            model=LIVE_MODEL,
            api_key=SecretStr(SYNTHETIC_CREDENTIAL),
            timeout_seconds=5,
            max_retries=1,
            prompts_root=tmp_path,
        )
    with pytest.raises(ValueError, match="absolute"):
        LiveGateway(
            base_url="https://user:pass@deploy.test/api/v1",
            model=LIVE_MODEL,
            api_key=SecretStr(SYNTHETIC_CREDENTIAL),
            timeout_seconds=5,
            max_retries=1,
            prompts_root=tmp_path,
        )
    with pytest.raises(ValueError, match="positive"):
        LiveGateway(
            base_url=LIVE_BASE_URL,
            model=LIVE_MODEL,
            api_key=SecretStr(SYNTHETIC_CREDENTIAL),
            timeout_seconds=0,
            max_retries=1,
            prompts_root=tmp_path,
        )
    with pytest.raises(ValueError, match="at most one"):
        LiveGateway(
            base_url=LIVE_BASE_URL,
            model=LIVE_MODEL,
            api_key=SecretStr(SYNTHETIC_CREDENTIAL),
            timeout_seconds=5,
            max_retries=2,
            prompts_root=tmp_path,
        )
    with pytest.raises(ValueError, match="model"):
        LiveGateway(
            base_url=LIVE_BASE_URL,
            model="   ",
            api_key=SecretStr(SYNTHETIC_CREDENTIAL),
            timeout_seconds=5,
            max_retries=1,
            prompts_root=tmp_path,
        )


def test_probe_on_first_call_measures_before_delegating_and_only_once(tmp_path: Path) -> None:
    """The app's wrapper satisfies ADR-013 without probing at construction or on every call."""
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble(
        generation=[
            _completion_response('{"headline": "first", "items": ["a"]}'),
            _completion_response('{"headline": "second", "items": ["b"]}'),
        ],
    )
    gateway = ProbeOnFirstCall(_gateway(double, prompts_root=tmp_path))

    assert double.requests == []

    first = gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)
    probe_calls = len(double.requests) - len(double.generation_requests())

    assert first.output.headline == "first"
    assert probe_calls > 0
    # The generation is the last request, so every probe call preceded it.
    assert double.requests[-1] is double.generation_requests()[-1]

    second = gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert second.output.headline == "second"
    assert len(double.generation_requests()) == 2
    # The second generation reuses the first measurement: no further probe calls were made.
    assert len(double.requests) - len(double.generation_requests()) == probe_calls


def test_probe_on_first_call_retries_a_failed_probe_on_the_next_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A provider that cannot be measured fails that call and is measured again next time."""
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble(
        generation=[_completion_response('{"headline": "after", "items": ["retry"]}')],
    )
    inner = _gateway(double, prompts_root=tmp_path)
    gateway = ProbeOnFirstCall(inner)
    attempts: list[str] = []

    def refuse() -> LiveProbeRecord:
        """Record the measurement and refuse it, standing in for an unreachable provider.

        Returns:
            Nothing: the call raises before a record exists.

        Raises:
            LiveProviderError: Always, as an unmeasurable provider does.
        """
        attempts.append("probe")
        raise LiveProviderError(
            ErrorCode.PROVIDER_UNAVAILABLE,
            "the synthetic provider could not be measured",
            kind=LiveFailureKind.CONNECTION,
        )

    monkeypatch.setattr(inner, "probe", refuse)

    with pytest.raises(LiveProviderError):
        gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert attempts == ["probe"]
    assert double.requests == []

    monkeypatch.undo()

    result = gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert result.output.headline == "after"
    assert attempts == ["probe"]


class ScriptedClock:
    """Monotonic clock double for the streaming diagnostic, reading prepared integers in order."""

    def __init__(self, *readings: int) -> None:
        """Store the readings the diagnostic will consume.

        Args:
            readings: Nanosecond readings, returned in call order.
        """
        self._readings = iter(readings)

    def __call__(self) -> int:
        """Return the next prepared reading.

        Returns:
            The next reading in the prepared sequence.

        Raises:
            StopIteration: If the diagnostic reads more times than the test prepared; a silent
                fallback value would hide a clock-read regression.
        """
        return next(self._readings)


def _publish_low_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    """Publish a documented, probe-verified `low` profile for the synthetic model.

    Args:
        monkeypatch: Fixture restoring the published registry after the test.
    """
    monkeypatch.setattr(
        inference_diagnostics,
        "REASONING_PROFILES",
        {
            (LIVE_MODEL, "low"): ReasoningProfile(
                model=LIVE_MODEL,
                effort="low",
                documented=True,
                verified=True,
                probe_mode="probe_measured",
            )
        },
    )


def _diagnostic_stream_response(content: str, *, usage: bool = True) -> httpx.Response:
    """Build one event-stream response carrying a whole answer and the terminal sentinel.

    Args:
        content: Answer text the one content delta carries. Synthetic test text only.
        usage: Whether the stream ends with a usage chunk.

    Returns:
        A 200 response whose media type is `text/event-stream`.
    """
    chunks: list[dict[str, object]] = [
        {
            "id": "chatcmpl-synthetic",
            "object": "chat.completion.chunk",
            "model": LIVE_MODEL,
            "choices": [
                {
                    "index": 0,
                    "delta": {"role": "assistant", "content": content},
                    "finish_reason": None,
                }
            ],
        }
    ]
    if usage:
        chunks.append(
            {
                "id": "chatcmpl-synthetic",
                "object": "chat.completion.chunk",
                "model": LIVE_MODEL,
                "choices": [],
                "usage": dict(REPORTED_USAGE),
            }
        )
    events = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
    return httpx.Response(
        200,
        content=f"{events}data: [DONE]\n\n".encode(),
        headers={"content-type": "text/event-stream"},
    )


def _encoded(value: object) -> bytes:
    """Serialise one captured body member for a byte-identity comparison.

    Args:
        value: One decoded member of a captured request body.

    Returns:
        The canonical JSON encoding of the member, so two captured requests can be compared byte
        for byte without depending on key order.
    """
    return json.dumps(value, sort_keys=True).encode()


def _assert_same_generation_inputs(
    low_body: Mapping[str, object], default_body: Mapping[str, object]
) -> None:
    """Assert a `low` request changed no member a generation would otherwise carry.

    Args:
        low_body: Captured body of the request that carried the reasoning member.
        default_body: Captured body of the same request without it.
    """
    assert set(low_body) - set(default_body) == {"reasoning_effort"}
    for member in ("messages", "model", "max_tokens"):
        assert _encoded(low_body[member]) == _encoded(default_body[member])


def test_a_default_diagnostic_request_carries_no_reasoning_member(tmp_path: Path) -> None:
    """The diagnostic's default request adds the stream members and no reasoning member."""
    _write_prompt(tmp_path, "analyse-job")
    double = DeployDouble(generation=[_diagnostic_stream_response(JOB_ANALYSIS_ANSWER)])
    gateway = _probed_gateway(double, tmp_path)

    attempt = gateway.open_diagnostic_stream("analyse-job", SYNTHETIC_CONTEXT, LIMITS)
    attempt.response.close()

    body = _request_document(double.generation_requests()[0])
    assert "reasoning_effort" not in body
    assert body["stream"] is True
    assert body["stream_options"] == {"include_usage": True}


def test_a_low_diagnostic_request_carries_the_documented_member_and_the_same_ceiling(
    tmp_path: Path,
) -> None:
    """`low` adds exactly the documented member and leaves every other input byte-identical."""
    _write_prompt(tmp_path, "analyse-job")
    double = DeployDouble(
        generation=[
            _diagnostic_stream_response(JOB_ANALYSIS_ANSWER),
            _diagnostic_stream_response(JOB_ANALYSIS_ANSWER),
        ]
    )
    gateway = _probed_gateway(double, tmp_path)

    default_attempt = gateway.open_diagnostic_stream("analyse-job", SYNTHETIC_CONTEXT, LIMITS)
    default_attempt.response.close()
    low_attempt = gateway.open_diagnostic_stream(
        "analyse-job", SYNTHETIC_CONTEXT, LIMITS, {"reasoning_effort": "low"}
    )
    low_attempt.response.close()

    default_request, low_request = double.generation_requests()
    default_body = _request_document(default_request)
    low_body = _request_document(low_request)
    assert low_body["reasoning_effort"] == "low"
    _assert_same_generation_inputs(low_body, default_body)
    assert low_body["max_tokens"] == LIMITS.max_output_tokens
    assert low_body["model"] == LIVE_MODEL


def test_a_foreign_body_member_is_refused_before_a_request_is_sent(tmp_path: Path) -> None:
    """Another key, an unpublished value or a non-mapping is refused with no request."""
    _write_prompt(tmp_path, "analyse-job")
    double = DeployDouble()
    gateway = _probed_gateway(double, tmp_path)
    # The probe's own calls are history; the refused calls must add none.
    double.requests.clear()

    with pytest.raises(ValueError, match="reasoning_effort"):
        gateway.open_diagnostic_stream(
            "analyse-job", SYNTHETIC_CONTEXT, LIMITS, {"model": "synthetic/other"}
        )
    with pytest.raises(ValueError, match="reasoning_effort"):
        gateway.open_diagnostic_stream(
            "analyse-job", SYNTHETIC_CONTEXT, LIMITS, {"reasoning_effort": "high"}
        )
    with pytest.raises(ValueError, match="mapping"):
        gateway.open_diagnostic_stream(
            "analyse-job",
            SYNTHETIC_CONTEXT,
            LIMITS,
            cast("Mapping[str, object]", ["reasoning_effort"]),
        )

    assert double.requests == []


def test_the_existing_three_argument_diagnostic_call_is_unchanged(tmp_path: Path) -> None:
    """The three-argument diagnostic call differs from buffered generation by two members only."""
    _write_prompt(tmp_path, "analyse-job")
    double = DeployDouble(
        generation=[
            _completion_response(JOB_ANALYSIS_ANSWER),
            _diagnostic_stream_response(JOB_ANALYSIS_ANSWER),
        ]
    )
    gateway = _probed_gateway(double, tmp_path)

    gateway.generate("analyse-job", SYNTHETIC_CONTEXT, job_analysis.JobAnalystProposal, LIMITS)
    attempt = gateway.open_diagnostic_stream("analyse-job", SYNTHETIC_CONTEXT, LIMITS)
    attempt.response.close()

    buffered_request, streamed_request = double.generation_requests()
    buffered_body = _request_document(buffered_request)
    streamed_body = _request_document(streamed_request)
    assert streamed_body == {
        **buffered_body,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    assert streamed_request.url == buffered_request.url
    assert streamed_request.headers["authorization"] == buffered_request.headers["authorization"]


def test_the_reasoning_diagnostic_accepts_the_live_gateway_as_its_body_transport(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A supported `low` diagnostic measures through the live gateway and records its policy."""
    _write_prompt(tmp_path, "analyse-job")
    _publish_low_profile(monkeypatch)
    double = DeployDouble(generation=[_diagnostic_stream_response(JOB_ANALYSIS_ANSWER)])
    gateway = _probed_gateway(double, tmp_path)
    diagnostics = StreamingDiagnosticGateway(
        gateway=gateway,
        clock=ScriptedClock(0, 1_000_000, 2_000_000),
        reasoning_transport=gateway,
    )

    completion = diagnostics.complete(
        DiagnosticRequest(
            task="analyse-job",
            context=SYNTHETIC_CONTEXT,
            limits=LIMITS,
            reasoning_effort="low",
        ),
        output_schema=job_analysis.JobAnalystProposal,
    )

    body = _request_document(double.generation_requests()[0])
    assert body["reasoning_effort"] == "low"
    observation = completion.observation
    assert observation.reasoning_effort == "low"
    assert observation.probe_mode == "probe_measured"
    assert observation.request_to_first_delta_ms == 1
    assert observation.request_to_completion_ms == 2
    assert completion.result.output == job_analysis.JobAnalystProposal.model_validate(
        json.loads(JOB_ANALYSIS_ANSWER)
    )


def test_a_buffered_low_generation_carries_the_member_and_still_validates(
    tmp_path: Path,
) -> None:
    """The buffered path can ask for `low` and still returns the strictly validated proposal."""
    _write_prompt(tmp_path, "analyse-job")
    double = DeployDouble(
        generation=[
            _completion_response(JOB_ANALYSIS_ANSWER),
            _completion_response(JOB_ANALYSIS_ANSWER),
        ]
    )
    gateway = _probed_gateway(double, tmp_path)

    default = gateway.generate(
        "analyse-job", SYNTHETIC_CONTEXT, job_analysis.JobAnalystProposal, LIMITS
    )
    low = gateway.generate(
        "analyse-job",
        SYNTHETIC_CONTEXT,
        job_analysis.JobAnalystProposal,
        LIMITS,
        {"reasoning_effort": "low"},
    )

    default_request, low_request = double.generation_requests()
    default_body = _request_document(default_request)
    low_body = _request_document(low_request)
    assert "reasoning_effort" not in default_body
    assert low_body["reasoning_effort"] == "low"
    _assert_same_generation_inputs(low_body, default_body)
    assert low_body["max_tokens"] == LIMITS.max_output_tokens
    expected = job_analysis.JobAnalystProposal.model_validate(json.loads(JOB_ANALYSIS_ANSWER))
    assert low.output == expected
    assert default.output == expected
    assert low.repairs == 0
    assert low.model_version == LIVE_MODEL


def test_a_buffered_foreign_body_member_is_refused_before_a_request_is_sent(
    tmp_path: Path,
) -> None:
    """The buffered path refuses a foreign member or value with no request and no result."""
    _write_prompt(tmp_path, "analyse-job")
    double = DeployDouble()
    gateway = _probed_gateway(double, tmp_path)
    # The probe's own calls are history; the refused calls must add none.
    double.requests.clear()

    with pytest.raises(ValueError, match="reasoning_effort"):
        gateway.generate(
            "analyse-job",
            SYNTHETIC_CONTEXT,
            job_analysis.JobAnalystProposal,
            LIMITS,
            {"temperature": 0},
        )
    with pytest.raises(ValueError, match="reasoning_effort"):
        gateway.generate(
            "analyse-job",
            SYNTHETIC_CONTEXT,
            job_analysis.JobAnalystProposal,
            LIMITS,
            {"reasoning_effort": "high"},
        )

    assert double.requests == []


def test_the_closed_reasoning_vocabulary_matches_the_published_constants() -> None:
    """The adapter's copy of the member and its vocabulary cannot drift from the published ones.

    Production code may not import the opt-in diagnostic module, so the adapter keeps its own copy
    of the provider's member and its closed vocabulary; this guard is what keeps the two copies
    equal without making the diagnostic a runtime dependency.
    """
    assert live.REASONING_EFFORT_MEMBER == inference_diagnostics.REASONING_EFFORT_MEMBER
    assert live.REASONING_EFFORTS == inference_diagnostics.REASONING_EFFORTS


def _job_document() -> dict[str, object]:
    """Return an editable copy of the synthetic valid job-analyst response.

    Returns:
        The decoded proposal document, ready for one test to change before it is serialised.
    """
    return cast("dict[str, object]", json.loads(JOB_ANALYSIS_ANSWER))


def _only_requirement(document: dict[str, object]) -> dict[str, object]:
    """Return the single requirement of one synthetic job-analyst document.

    Args:
        document: Decoded proposal document, shaped as `JOB_ANALYSIS_ANSWER` writes it.

    Returns:
        The requirement, as a mapping one test may edit.

    Raises:
        AssertionError: If the synthetic document is not shaped as the suite wrote it.
    """
    requirements = document.get("requirements")
    if not isinstance(requirements, list) or len(cast("list[object]", requirements)) != 1:
        raise AssertionError("the synthetic job answer carries exactly one requirement")
    requirement = cast("list[object]", requirements)[0]
    if not isinstance(requirement, dict):
        raise AssertionError("a synthetic requirement is a JSON object")
    return cast("dict[str, object]", requirement)


def _only_span(requirement: dict[str, object]) -> dict[str, object]:
    """Return the single source span of one synthetic job requirement.

    Args:
        requirement: Decoded requirement, shaped as `JOB_ANALYSIS_ANSWER` writes it.

    Returns:
        The span, as a mapping one test may edit.

    Raises:
        AssertionError: If the synthetic requirement is not shaped as the suite wrote it.
    """
    spans = requirement.get("spans")
    if not isinstance(spans, list) or len(cast("list[object]", spans)) != 1:
        raise AssertionError("the synthetic requirement carries exactly one span")
    span = cast("list[object]", spans)[0]
    if not isinstance(span, dict):
        raise AssertionError("a synthetic span is a JSON object")
    return cast("dict[str, object]", span)


def _repair_instruction_of(body: Mapping[str, object]) -> str:
    """Return the repair instruction one recorded request appended.

    Args:
        body: Decoded request body of the repair call.

    Returns:
        The content of the request's final user message.

    Raises:
        AssertionError: If the request is not shaped like a repair call.
    """
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise AssertionError("a repair request carries messages")
    last = cast("list[object]", messages)[-1]
    if not isinstance(last, dict):
        raise AssertionError("a repair message is a JSON object")
    content = cast("dict[str, object]", last).get("content")
    if not isinstance(content, str):
        raise AssertionError("a repair instruction is text")
    return content


def _assistant_history(body: Mapping[str, object]) -> str:
    """Return the invalid answer a repair request echoes as conversation history.

    Args:
        body: Decoded request body of the repair call.

    Returns:
        The content of the assistant message the repair appended.

    Raises:
        AssertionError: If the request carries no assistant message.
    """
    messages = body.get("messages")
    if not isinstance(messages, list):
        raise AssertionError("a repair request carries messages")
    for message in cast("list[object]", messages):
        if not isinstance(message, dict):
            continue
        decoded = cast("dict[str, object]", message)
        if decoded.get("role") != "assistant":
            continue
        content = decoded.get("content")
        if isinstance(content, str):
            return content
    raise AssertionError("a repair request echoes the invalid answer as assistant history")


def _invalid_log_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Return the adapter's own exhausted-attempt log lines.

    Args:
        caplog: Captured log records of the current test.

    Returns:
        The formatted messages of the gateway's `generate_invalid` records, in order.
    """
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "roleward.adapters.llm.live"
        and "live_gateway.generate_invalid" in record.getMessage()
    ]


def test_a_schema_failure_repairs_with_the_missing_field_category(tmp_path: Path) -> None:
    """Valid JSON that omits a required field is repaired against that field, not against JSON."""
    _write_prompt(tmp_path, "analyse-job")
    double = DeployDouble(
        generation=[
            _completion_response('{"unknowns": []}'),
            _completion_response(JOB_ANALYSIS_ANSWER),
        ]
    )
    gateway = _probed_gateway(double, tmp_path)

    result = gateway.generate(
        "analyse-job", SYNTHETIC_CONTEXT, job_analysis.JobAnalystProposal, LIMITS
    )

    assert result.repairs == 1
    repair = _repair_instruction_of(_request_document(double.generation_requests()[1]))
    assert repair.startswith("Your previous reply omitted the required field(s) `requirements`.")
    assert "{fields}" not in repair
    assert "not valid JSON" not in repair


def test_a_span_bounds_failure_repairs_with_the_span_category(tmp_path: Path) -> None:
    """An inverted span is repaired with the code-point rule instead of a JSON complaint."""
    _write_prompt(tmp_path, "analyse-job")
    document = _job_document()
    span = _only_span(_only_requirement(document))
    span["start"] = 5
    span["end"] = 2
    double = DeployDouble(
        generation=[
            _completion_response(json.dumps(document)),
            _completion_response(JOB_ANALYSIS_ANSWER),
        ]
    )
    gateway = _probed_gateway(double, tmp_path)

    result = gateway.generate(
        "analyse-job", SYNTHETIC_CONTEXT, job_analysis.JobAnalystProposal, LIMITS
    )

    assert result.repairs == 1
    repair = _repair_instruction_of(_request_document(double.generation_requests()[1]))
    assert repair == REPAIR_INSTRUCTIONS[RepairCategory.SPAN_BOUNDS]
    assert "source[start:end]" in repair


def test_a_basis_priority_failure_repairs_with_its_category(tmp_path: Path) -> None:
    """An explicit item's priority must match the wording it quotes, and the repair says so."""
    _write_prompt(tmp_path, "analyse-job")
    document = _job_document()
    _only_requirement(document)["priority"] = "essential"
    double = DeployDouble(
        generation=[
            _completion_response(json.dumps(document)),
            _completion_response(JOB_ANALYSIS_ANSWER),
        ]
    )
    gateway = _probed_gateway(double, tmp_path)

    result = gateway.generate(
        "analyse-job", SYNTHETIC_CONTEXT, job_analysis.JobAnalystProposal, LIMITS
    )

    assert result.repairs == 1
    repair = _repair_instruction_of(_request_document(double.generation_requests()[1]))
    assert repair == REPAIR_INSTRUCTIONS[RepairCategory.BASIS_PRIORITY]
    assert "priority must match the quoted wording" in repair


def test_a_skill_identifier_failure_repairs_with_its_category(tmp_path: Path) -> None:
    """A value without the canonical `skill:` prefix is repaired with the catalogue rule."""
    _write_prompt(tmp_path, "analyse-job")
    document = _job_document()
    _only_requirement(document)["skill"] = "rest-resource-modelling"
    double = DeployDouble(
        generation=[
            _completion_response(json.dumps(document)),
            _completion_response(JOB_ANALYSIS_ANSWER),
        ]
    )
    gateway = _probed_gateway(double, tmp_path)

    result = gateway.generate(
        "analyse-job", SYNTHETIC_CONTEXT, job_analysis.JobAnalystProposal, LIMITS
    )

    assert result.repairs == 1
    repair = _repair_instruction_of(_request_document(double.generation_requests()[1]))
    assert repair == REPAIR_INSTRUCTIONS[RepairCategory.SKILL_IDENTIFIER]
    assert "skill:<slug>" in repair


def test_malformed_json_keeps_the_json_repair(tmp_path: Path) -> None:
    """A reply that did not decode at all still gets the one-JSON-object instruction."""
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble(
        generation=[
            _completion_response("not-json at all"),
            _completion_response('{"headline": "synthetic", "items": ["repaired"]}'),
        ]
    )
    gateway = _probed_gateway(double, tmp_path)

    result = gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert result.repairs == 1
    repair = _repair_instruction_of(_request_document(double.generation_requests()[1]))
    assert repair == REPAIR_INSTRUCTIONS[RepairCategory.MALFORMED_JSON]
    assert "was not valid JSON" in repair


def test_an_unclassified_field_failure_uses_the_generic_category(tmp_path: Path) -> None:
    """A failure the classifier does not know is repaired generically and names nothing invented."""
    _write_prompt(tmp_path, "contract-probe")
    double = DeployDouble(
        generation=[
            _completion_response(
                '{"headline": "synthetic", "items": [], "synthetic_extra": "value"}'
            ),
            _completion_response('{"headline": "synthetic", "items": ["repaired"]}'),
        ]
    )
    gateway = _probed_gateway(double, tmp_path)

    result = gateway.generate("contract-probe", SYNTHETIC_CONTEXT, LiveProbeProposal, LIMITS)

    assert result.repairs == 1
    repair = _repair_instruction_of(_request_document(double.generation_requests()[1]))
    assert repair == REPAIR_INSTRUCTIONS[RepairCategory.GENERIC_SCHEMA]
    assert "synthetic_extra" not in repair


def test_a_second_invalid_response_ends_without_a_result(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """One repair, then the port's invalid-output failure: no third call and no result."""
    _write_prompt(tmp_path, "analyse-job")
    double = DeployDouble(
        generation=[
            _completion_response('{"unknowns": []}'),
            _completion_response(json.dumps({"requirements": "not-a-list"})),
        ]
    )
    gateway = _probed_gateway(double, tmp_path)

    with caplog.at_level(logging.WARNING, logger="roleward.adapters.llm.live"):
        with pytest.raises(ModelGatewayError) as caught:
            gateway.generate(
                "analyse-job", SYNTHETIC_CONTEXT, job_analysis.JobAnalystProposal, LIMITS
            )

    error = caught.value
    assert error.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert error.retryable is False
    assert dict(error.details) == {
        "task": "analyse-job",
        "prompt_version": "v1",
        "output_schema": "JobAnalystProposal",
        "attempts": 2,
        "failure_kind": "schema",
    }
    assert len(double.generation_requests()) == 2
    lines = _invalid_log_lines(caplog)
    assert len(lines) == 1
    assert "failure_kinds=schema,schema" in lines[0]
    assert "repair_categories=missing_field,generic_schema" in lines[0]


def test_a_unique_sensitive_marker_never_reaches_the_repair_instruction_or_a_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Model text, including an invented field name, stays out of instructions, logs and errors."""
    _write_prompt(tmp_path, "analyse-job")
    first = _job_document()
    _only_requirement(first)["skill"] = f"skill:{REPAIR_MARKER}"
    first[REPAIR_MARKER] = REPAIR_MARKER
    second = _job_document()
    _only_requirement(second)["priority"] = "essential"
    second[REPAIR_MARKER] = REPAIR_MARKER
    double = DeployDouble(
        generation=[
            _completion_response(json.dumps(first)),
            _completion_response(json.dumps(second)),
        ]
    )
    gateway = _probed_gateway(double, tmp_path)

    with caplog.at_level(logging.DEBUG, logger="roleward.adapters.llm.live"):
        with pytest.raises(ModelGatewayError) as caught:
            gateway.generate(
                "analyse-job", SYNTHETIC_CONTEXT, job_analysis.JobAnalystProposal, LIMITS
            )

    repair_body = _request_document(double.generation_requests()[1])
    repair = _repair_instruction_of(repair_body)
    assert repair == REPAIR_INSTRUCTIONS[RepairCategory.SKILL_IDENTIFIER]
    assert REPAIR_MARKER not in repair
    # The invalid answer travels as conversation history, which is the request and not a log.
    assert REPAIR_MARKER in _assistant_history(repair_body)
    error = caught.value
    assert REPAIR_MARKER not in str(error)
    assert REPAIR_MARKER not in repr(error)
    assert REPAIR_MARKER not in "".join(traceback.format_exception(error))
    assert all(REPAIR_MARKER not in value for value in map(str, error.details.values()))
    assert caplog.records
    assert all(REPAIR_MARKER not in record.getMessage() for record in caplog.records)
    lines = _invalid_log_lines(caplog)
    assert len(lines) == 1
    assert "repair_categories=skill_identifier,basis_priority" in lines[0]


def test_the_repair_still_respects_the_one_repair_and_output_ceiling(tmp_path: Path) -> None:
    """The classified repair is still one call at the caller's exact output ceiling."""
    _write_prompt(tmp_path, "analyse-job")
    double = DeployDouble(
        generation=[
            _completion_response('{"unknowns": []}'),
            _completion_response(JOB_ANALYSIS_ANSWER),
        ]
    )
    gateway = _probed_gateway(double, tmp_path)

    result = gateway.generate(
        "analyse-job", SYNTHETIC_CONTEXT, job_analysis.JobAnalystProposal, LIMITS
    )

    assert MAX_SCHEMA_REPAIRS == 1
    assert LIMITS.max_repairs == 1
    assert result.repairs == 1
    requests = double.generation_requests()
    # A third call would find no scripted response and raise, so the count is the whole limit.
    assert len(requests) == 2
    for request in requests:
        assert _request_document(request)["max_tokens"] == LIMITS.max_output_tokens
    assert _message_roles(_request_document(requests[1])) == ["system", "user", "assistant", "user"]
    assert result.output == job_analysis.JobAnalystProposal.model_validate(
        json.loads(JOB_ANALYSIS_ANSWER)
    )
