"""Mocked-SSE tests for the streaming diagnostic transport: TTFT, usage, redaction and baseline.

INF-C03 measures the provider's own time to first answer delta through the live gateway boundary.
Every proof here runs offline against an in-memory `httpx.MockTransport`: no socket is opened, no
provider is contacted and no credential, prompt or learner text outside this module is used. The
suite's autouse network guard therefore stays on.

The properties, in the order the card asks for them:

* the streamed request differs from the buffered one by exactly `stream` and
  `stream_options.include_usage`, on the same endpoint, headers, model and ceiling;
* the first-delta figure is the clock at the first non-empty content delta, and role-only, empty,
  reasoning, heartbeat and comment events never move it;
* a stream with no content delta reports `None`, never zero, and produces no result;
* the assembled text runs through the same strict validation, so partial, truncated or
  schema-invalid text raises instead of becoming a result even when it looked like JSON;
* the terminal chunk's usage document is the only usage figure, and its absence stays unknown;
* a non-event-stream body, a body whose first non-blank line is not `data:` and a read timeout each
  fail with a redacted closed kind;
* the observation carries no prompt, delta, URL or credential, and its field set has no text field;
* a reasoning profile is published as data: `default` omits the member from the body, `low` sends it
  only from a supported profile through the member seam, and an unsupported profile refuses before
  any transport opens;
* the buffered `LiveGateway` path still returns its validated result and its typed failure envelope.
"""

from __future__ import annotations

import json
import traceback
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import fields
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
from pydantic import SecretStr

from roleward.adapters.llm import inference_diagnostics
from roleward.adapters.llm.inference_diagnostics import (
    PROBE_MODES,
    REASONING_EFFORTS,
    TERMINATIONS,
    DiagnosticCompletion,
    DiagnosticRequest,
    ReasoningEffort,
    ReasoningProfile,
    StreamingDiagnosticGateway,
    StreamObservation,
)
from roleward.adapters.llm.live import (
    PROBE_MAX_OUTPUT_TOKENS,
    DiagnosticStreamAttempt,
    LiveFailureKind,
    LiveGateway,
    LiveProviderError,
    ProviderUsage,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import Usage
from roleward.engine.ports.model_gateway import GenerationLimits, ModelGatewayError

#: Synthetic endpoint and model; neither is the owner's account or a reachable host.
LIVE_BASE_URL: Final[str] = "https://deploy.test/api/v1"
LIVE_MODEL: Final[str] = "synthetic/model-v1"

#: A synthetic credential planted so a test can prove it never reaches the observation.
SYNTHETIC_CREDENTIAL: Final[str] = "synthetic-credential-not-a-real-key"

#: Marker planted in the prompt, the context, delta text and refused bodies, to prove redaction.
REDACTION_MARKER: Final[str] = "ROLEWARD_DIAGNOSTIC_MARKER_5c81"

#: Synthetic prompt asset text written into a throwaway prompt tree.
SYNTHETIC_PROMPT: Final[str] = f"Synthetic diagnostic prompt {REDACTION_MARKER}: one JSON object."

#: Synthetic engine context. It is data, never an instruction this adapter obeys.
SYNTHETIC_CONTEXT: Final[str] = f"Synthetic diagnostic context {REDACTION_MARKER}."

#: Budget every call uses. The ceiling is far below Deploy's documented 16,384.
LIMITS: Final[GenerationLimits] = GenerationLimits(max_output_tokens=256, max_context_tokens=2048)

#: One synthetic answer that satisfies `DiagnosticProposal`.
ANSWER: Final[Mapping[str, object]] = {"headline": "synthetic", "items": ["delta", "stream"]}

#: Usage a mocked terminal chunk reports, with the cached figure the provider reports separately.
REPORTED_USAGE: Final[Mapping[str, object]] = {
    "prompt_tokens": 5,
    "completion_tokens": 2,
    "total_tokens": 7,
    "prompt_tokens_details": {"cached_tokens": 1},
}

#: Backend root, resolved from this file so the import scan assumes no working directory.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: Production trees the diagnostic transport must never be selected from (the dev tooling owns it).
PRODUCTION_TREES: Final[tuple[Path, ...]] = (
    BACKEND_ROOT / "roleward" / "api",
    BACKEND_ROOT / "roleward" / "engine",
    BACKEND_ROOT / "roleward" / "adapters",
)


class DiagnosticProposal(StrictModel):
    """Synthetic strict output model an assembled diagnostic stream must satisfy."""

    headline: str
    items: tuple[str, ...]


class FakeClock:
    """Injected monotonic clock in nanoseconds whose readings a test scripts in advance.

    Each call returns the next scripted reading and the last reading repeats, so a test states the
    readings of one stream — request start, first content delta, completion — and a test that
    scripts only two cannot silently be read three times.

    Raises:
        ValueError: If the test scripts no reading at all, which would make every duration
            meaningless.
    """

    def __init__(self, *readings: int) -> None:
        """Store the scripted readings in call order.

        Args:
            readings: Clock readings in integer nanoseconds, in the order the transport reads them.

        Raises:
            ValueError: If no reading was scripted.
        """
        if not readings:
            raise ValueError("a fake clock needs at least one reading")
        self._readings = list(readings)
        self.calls = 0

    def __call__(self) -> int:
        """Return the next scripted reading, repeating the last one.

        Returns:
            The clock reading in integer nanoseconds. The last reading repeats, so an unexpected
            extra read cannot index past the script and hide itself.
        """
        index = min(self.calls, len(self._readings) - 1)
        self.calls += 1
        return self._readings[index]


class TimedOutStream(httpx.SyncByteStream):
    """A provider byte stream that delivers one chunk and then exceeds the read timeout."""

    def __init__(self, payload: bytes) -> None:
        """Prepare the stream.

        Args:
            payload: Bytes delivered before the timeout, already a complete SSE event.
        """
        self._payload = payload

    def __iter__(self) -> Iterator[bytes]:
        """Yield the first chunk and then raise, as a stalled read does.

        Yields:
            The prepared chunk once.

        Raises:
            httpx.ReadTimeout: Always, after the first chunk.
        """
        yield self._payload
        raise httpx.ReadTimeout("synthetic read timeout")


class DiagnosticProvider:
    """Mock Deploy transport answering the probe, scripted buffered completions and streams.

    Probe calls are recognised by their small completion budget, which no generation uses. A
    diagnostic request is the one that carries `stream`; every other generation is buffered. A
    configured status answers every later generation call, so a failure envelope can be asserted.
    """

    def __init__(
        self,
        *,
        streams: Sequence[httpx.Response] = (),
        buffered: Sequence[httpx.Response] = (),
    ) -> None:
        """Configure the synthetic provider's scripted answers.

        Args:
            streams: Diagnostic responses, consumed in call order.
            buffered: Buffered completion responses, consumed in call order.
        """
        self.requests: list[httpx.Request] = []
        self.generation_status: int | None = None
        self.generation_body: str = ""
        self._streams = list(streams)
        self._buffered = list(buffered)

    def handler(self, request: httpx.Request) -> httpx.Response:
        """Answer one request as the synthetic provider.

        Args:
            request: Request the gateway sent. It is recorded before answering.

        Returns:
            The scripted response for that request kind.

        Raises:
            AssertionError: If the request kind has no scripted response left, which makes a test's
                expectation about the number of calls explicit.
        """
        self.requests.append(request)
        body = _request_document(request)
        if body.get("max_tokens") == PROBE_MAX_OUTPUT_TOKENS:
            return _probe_response(body)
        if body.get("stream") is True:
            if not self._streams:
                raise AssertionError("no scripted diagnostic stream remains")
            return self._streams.pop(0)
        if self.generation_status is not None:
            return httpx.Response(self.generation_status, text=self.generation_body)
        if not self._buffered:
            raise AssertionError("no scripted buffered completion remains")
        return self._buffered.pop(0)

    def generation_requests(self) -> list[httpx.Request]:
        """Return the recorded requests that were not probe calls.

        Returns:
            The generation requests, in call order, buffered and diagnostic alike.
        """
        return [
            request
            for request in self.requests
            if _request_document(request).get("max_tokens") != PROBE_MAX_OUTPUT_TOKENS
        ]


def _request_document(request: httpx.Request) -> dict[str, object]:
    """Read one recorded request body as a JSON object.

    Args:
        request: Request the mocked transport received.

    Returns:
        The decoded Chat Completions body.

    Raises:
        AssertionError: If the body is not a JSON object.
    """
    decoded: object = json.loads(request.content)
    if not isinstance(decoded, dict):
        raise AssertionError("a live request body must be a JSON object")
    return cast("dict[str, object]", decoded)


def _probe_response(body: Mapping[str, object]) -> httpx.Response:
    """Answer one capability probe call with a minimal accepted measurement.

    Args:
        body: Decoded probe request.

    Returns:
        A stream for the probe's streaming call, otherwise one buffered JSON completion. Every
        optional probe field is accepted, so the measured record claims JSON mode and streaming.
    """
    if body.get("stream") is True:
        return _sse_response(
            [
                _delta_event({"role": "assistant", "content": "ok"}),
                _usage_event(REPORTED_USAGE),
            ]
        )
    return _completion_response({"ok": True})


def _completion_response(answer: Mapping[str, object]) -> httpx.Response:
    """Build one buffered Chat Completions response carrying a synthetic answer.

    Args:
        answer: JSON document the assistant message contains.

    Returns:
        A 200 response with the OpenAI-compatible envelope shape.
    """
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-synthetic",
            "object": "chat.completion",
            "model": LIVE_MODEL,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": json.dumps(dict(answer))},
                    "finish_reason": "stop",
                }
            ],
            "usage": dict(REPORTED_USAGE),
        },
    )


def _delta_event(delta: Mapping[str, object]) -> str:
    """Render one streamed delta chunk as an SSE data line.

    Args:
        delta: The `choices[0].delta` object.

    Returns:
        The complete `data:` line, without its terminating blank line.
    """
    return "data: " + json.dumps({"choices": [{"index": 0, "delta": dict(delta)}]})


def _text_event(text: str) -> str:
    """Render one content delta as an SSE data line.

    Args:
        text: Content fragment the chunk carries.

    Returns:
        The complete `data:` line.
    """
    return _delta_event({"content": text})


def _usage_event(usage: Mapping[str, object]) -> str:
    """Render one terminal usage chunk, which carries no choices, as an SSE data line.

    Args:
        usage: The chunk's top-level usage document.

    Returns:
        The complete `data:` line.
    """
    return "data: " + json.dumps({"choices": [], "usage": dict(usage)})


def _sse_response(events: Sequence[str], *, sentinel: bool = True) -> httpx.Response:
    """Build one Server-Sent Events response from prepared lines.

    Args:
        events: Lines of the body, in order. A blank entry is a blank line.
        sentinel: Whether to append the documented `data: [DONE]` terminator.

    Returns:
        A 200 response whose media type is `text/event-stream`.
    """
    body = "".join(f"{event}\n\n" for event in events)
    if sentinel:
        body = f"{body}data: [DONE]\n\n"
    return httpx.Response(
        200,
        content=body.encode(),
        headers={"content-type": "text/event-stream"},
    )


def _timed_out_response(events: Sequence[str]) -> httpx.Response:
    """Build a stream that delivers the given events and then exceeds the read timeout.

    Args:
        events: Lines delivered before the timeout.

    Returns:
        A 200 event-stream response whose byte stream raises `httpx.ReadTimeout`.
    """
    payload = "".join(f"{event}\n\n" for event in events).encode()
    return httpx.Response(
        200,
        stream=TimedOutStream(payload),
        headers={"content-type": "text/event-stream"},
    )


def _write_prompt(prompts_root: Path, task: str) -> None:
    """Write one versioned prompt asset into a throwaway prompt tree.

    Args:
        prompts_root: Prompt tree root, usually `tmp_path`.
        task: Task slug directory.
    """
    directory = prompts_root / "tasks" / task / "v1"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "prompt.md").write_text(SYNTHETIC_PROMPT, encoding="utf-8")


def _probed_gateway(provider: DiagnosticProvider, prompts_root: Path) -> LiveGateway:
    """Build one live gateway over the mocked transport and run its capability probe.

    Args:
        provider: Synthetic provider handling every request.
        prompts_root: Throwaway prompt tree.

    Returns:
        A probed gateway that contacts only the mocked transport.
    """
    gateway = LiveGateway(
        base_url=LIVE_BASE_URL,
        model=LIVE_MODEL,
        api_key=SecretStr(SYNTHETIC_CREDENTIAL),
        timeout_seconds=5,
        max_retries=1,
        transport=httpx.MockTransport(provider.handler),
        prompts_root=prompts_root,
    )
    gateway.probe()
    return gateway


def _diagnostic(
    gateway: LiveGateway, *readings: int
) -> tuple[StreamingDiagnosticGateway, FakeClock]:
    """Build one diagnostic transport over a live gateway and a scripted clock.

    Args:
        gateway: The probed live gateway the stream is sent through.
        readings: Clock readings in integer nanoseconds, in call order.

    Returns:
        The diagnostic transport and the clock, so a test can assert the reading count.
    """
    clock = FakeClock(*readings)
    return StreamingDiagnosticGateway(gateway=gateway, clock=clock), clock


def _request(task: str = "analysis", effort: ReasoningEffort = "default") -> DiagnosticRequest:
    """Build the diagnostic request every test sends.

    Args:
        task: Task slug whose prompt asset the stream must use.
        effort: Reasoning policy the request asks for.

    Returns:
        The request record with the synthetic context, the shared budget and that policy.
    """
    return DiagnosticRequest(
        task=task, context=SYNTHETIC_CONTEXT, limits=LIMITS, reasoning_effort=effort
    )


class RecordingReasoningTransport:
    """Member seam double that records the request members a reasoning profile asks for.

    `LiveGateway.open_diagnostic_stream` cannot carry an extra body member, so this records what a
    supported `low` profile would add and answers with one prepared event stream. Nothing here
    contacts a provider: it is the seam, not a transport.
    """

    def __init__(self, response: httpx.Response) -> None:
        """Prepare the one response this transport answers with.

        Args:
            response: Event-stream response the diagnostic reads.
        """
        self.members: list[Mapping[str, object]] = []
        self._response = response

    def open_diagnostic_stream(
        self,
        task: str,
        context: str,
        limits: GenerationLimits,
        body_members: Mapping[str, object],
    ) -> DiagnosticStreamAttempt:
        """Record the members and return the prepared response.

        Args:
            task: Task slug the diagnostic asked for; unused.
            context: Untrusted request context; unused.
            limits: Generation budget; unused.
            body_members: Members the reasoning profile adds.

        Returns:
            The prepared unread response with scripted provenance.
        """
        del task, context, limits
        self.members.append(dict(body_members))
        return DiagnosticStreamAttempt(
            response=self._response, prompt_version="v1", model_version=LIVE_MODEL
        )


def _publish(monkeypatch: pytest.MonkeyPatch, profile: ReasoningProfile) -> None:
    """Publish one reasoning profile as data, so a gate is provable with no network.

    Args:
        monkeypatch: Fixture restoring the published registry after the test.
        profile: The one profile the diagnostic may resolve for its model and effort.
    """
    monkeypatch.setattr(
        inference_diagnostics,
        "REASONING_PROFILES",
        {(profile.model, profile.effort): profile},
    )


def test_the_stream_adds_only_stream_and_usage_members_to_the_buffered_request(
    tmp_path: Path,
) -> None:
    """The diagnostic call differs from the buffered one by exactly two request members."""
    _write_prompt(tmp_path, "analysis")
    provider = DiagnosticProvider(
        buffered=[_completion_response(ANSWER)],
        streams=[_sse_response([_text_event(json.dumps(dict(ANSWER)))])],
    )
    gateway = _probed_gateway(provider, tmp_path)
    buffered = gateway.generate("analysis", SYNTHETIC_CONTEXT, DiagnosticProposal, LIMITS)
    diagnostics, _ = _diagnostic(gateway, 0, 1_000_000, 2_000_000)

    completion = diagnostics.complete(_request(), output_schema=DiagnosticProposal)

    buffered_request, streamed_request = provider.generation_requests()
    buffered_body = _request_document(buffered_request)
    streamed_body = _request_document(streamed_request)
    assert streamed_body == {
        **buffered_body,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    assert streamed_request.url == buffered_request.url
    assert streamed_body["model"] == buffered_body["model"] == LIVE_MODEL
    assert streamed_body["max_tokens"] == buffered_body["max_tokens"] == 256
    assert streamed_request.headers["authorization"] == buffered_request.headers["authorization"]
    assert streamed_request.headers["content-type"] == buffered_request.headers["content-type"]
    assert completion.result.output == buffered.output
    assert completion.result.prompt_version == "v1"
    assert completion.result.model_version == LIVE_MODEL
    assert completion.result.repairs == 0


def test_the_default_profile_omits_the_reasoning_member_from_the_body(tmp_path: Path) -> None:
    """The default policy asks for no reasoning member and the observation says so."""
    _write_prompt(tmp_path, "analysis")
    provider = DiagnosticProvider(streams=[_sse_response([_text_event(json.dumps(dict(ANSWER)))])])
    gateway = _probed_gateway(provider, tmp_path)
    diagnostics, _ = _diagnostic(gateway, 0, 1_000_000, 2_000_000)

    request = _request()
    assert request.reasoning_effort == "default"
    completion = diagnostics.complete(request, output_schema=DiagnosticProposal)

    streamed_body = _request_document(provider.generation_requests()[0])
    assert "reasoning_effort" not in streamed_body
    assert completion.observation.reasoning_effort == "default"
    assert completion.observation.probe_mode == "not_required"
    assert completion.result.output == DiagnosticProposal(
        headline="synthetic", items=("delta", "stream")
    )


def test_the_low_profile_sends_the_member_only_to_a_supported_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A supported `low` profile adds exactly its documented member, and only on that policy."""
    _write_prompt(tmp_path, "analysis")
    _publish(
        monkeypatch,
        ReasoningProfile(
            model=LIVE_MODEL,
            effort="low",
            documented=True,
            verified=True,
            probe_mode="probe_measured",
        ),
    )
    answer = json.dumps(dict(ANSWER))
    provider = DiagnosticProvider(streams=[_sse_response([_text_event(answer)])])
    gateway = _probed_gateway(provider, tmp_path)
    transport = RecordingReasoningTransport(_sse_response([_text_event(answer)]))
    clock = FakeClock(0, 1_000_000, 2_000_000)
    diagnostics = StreamingDiagnosticGateway(
        gateway=gateway, clock=clock, reasoning_transport=transport
    )

    completion = diagnostics.complete(_request(effort="low"), output_schema=DiagnosticProposal)

    assert transport.members == [{"reasoning_effort": "low"}]
    assert completion.observation.reasoning_effort == "low"
    assert completion.observation.probe_mode == "probe_measured"
    assert completion.result.output == DiagnosticProposal(
        headline="synthetic", items=("delta", "stream")
    )
    # The default policy never touches the member seam and never adds the member to the body.
    default = diagnostics.complete(_request(), output_schema=DiagnosticProposal)
    assert default.observation.reasoning_effort == "default"
    assert default.observation.probe_mode == "not_required"
    assert transport.members == [{"reasoning_effort": "low"}]
    assert "reasoning_effort" not in _request_document(provider.generation_requests()[0])
    # Without a transport that can carry the member the profile refuses instead of silently
    # measuring the provider's default policy under a `low` label.
    sealed, _ = _diagnostic(gateway, 0, 1_000_000, 2_000_000)
    with pytest.raises(LiveProviderError) as caught:
        sealed.complete(_request(effort="low"), output_schema=DiagnosticProposal)
    assert caught.value.kind is LiveFailureKind.PROBE_MISMATCH
    assert sealed.last_observation is None
    assert len(provider.generation_requests()) == 1


def test_an_unsupported_profile_refuses_before_the_transport_opens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A documented but unverified `low` profile refuses with no request and no observation."""
    _write_prompt(tmp_path, "analysis")
    _publish(
        monkeypatch,
        ReasoningProfile(
            model=LIVE_MODEL,
            effort="low",
            documented=True,
            verified=False,
            probe_mode="documented_only",
        ),
    )
    provider = DiagnosticProvider(streams=[])
    gateway = _probed_gateway(provider, tmp_path)
    transport = RecordingReasoningTransport(_sse_response([_text_event(json.dumps(dict(ANSWER)))]))
    diagnostics = StreamingDiagnosticGateway(
        gateway=gateway, clock=FakeClock(0, 1_000_000), reasoning_transport=transport
    )

    with pytest.raises(LiveProviderError) as caught:
        diagnostics.complete(_request(effort="low"), output_schema=DiagnosticProposal)

    error = caught.value
    assert error.kind is LiveFailureKind.PROBE_MISMATCH
    assert error.code is ErrorCode.PROVIDER_UNAVAILABLE
    assert error.status is None
    assert error.retryable is False
    assert REDACTION_MARKER not in str(error)
    assert SYNTHETIC_CREDENTIAL not in repr(error)
    assert transport.members == []
    assert provider.generation_requests() == []
    assert diagnostics.last_observation is None


def test_the_observation_records_the_effort_probe_mode_and_usage_availability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The observation states the policy, the evidence behind it and whether usage was reported."""
    _write_prompt(tmp_path, "analysis")
    _publish(
        monkeypatch,
        ReasoningProfile(
            model=LIVE_MODEL,
            effort="low",
            documented=True,
            verified=True,
            probe_mode="probe_measured",
        ),
    )
    answer = json.dumps(dict(ANSWER))
    provider = DiagnosticProvider(
        streams=[
            _sse_response([_text_event(answer), _usage_event(REPORTED_USAGE)]),
            _sse_response([_text_event(answer)]),
        ]
    )
    gateway = _probed_gateway(provider, tmp_path)
    transport = RecordingReasoningTransport(_sse_response([_text_event(answer)]))
    diagnostics = StreamingDiagnosticGateway(
        gateway=gateway, clock=FakeClock(0, 1_000_000, 2_000_000), reasoning_transport=transport
    )

    reported = diagnostics.complete(_request(), output_schema=DiagnosticProposal)
    unreported = diagnostics.complete(_request(effort="low"), output_schema=DiagnosticProposal)

    assert (reported.observation.reasoning_effort, reported.observation.probe_mode) == (
        "default",
        "not_required",
    )
    assert reported.observation.usage is not None
    assert reported.result.usage.input_tokens == 5
    assert reported.result.usage.output_tokens == 2
    assert (unreported.observation.reasoning_effort, unreported.observation.probe_mode) == (
        "low",
        "probe_measured",
    )
    assert unreported.observation.usage is None
    assert unreported.result.usage.input_tokens is None
    assert unreported.result.usage.unknown is True
    observation = unreported.observation
    assert observation.reasoning_effort in REASONING_EFFORTS
    assert observation.probe_mode in PROBE_MODES
    assert {item.name for item in fields(StreamObservation)}.isdisjoint(
        {"prompt", "context", "delta", "text", "content"}
    )


def test_the_first_nonempty_content_delta_is_the_first_token_time(tmp_path: Path) -> None:
    """TTFT is the clock at the first non-empty content delta, not at the first byte read."""
    _write_prompt(tmp_path, "analysis")
    answer = json.dumps(dict(ANSWER))
    provider = DiagnosticProvider(
        streams=[
            _sse_response(
                [
                    _delta_event({"role": "assistant"}),
                    _text_event(answer[:20]),
                    _text_event(answer[20:]),
                    _usage_event(REPORTED_USAGE),
                ]
            )
        ]
    )
    gateway = _probed_gateway(provider, tmp_path)
    diagnostics, clock = _diagnostic(gateway, 1_000_000, 6_000_000, 21_000_000)

    completion = diagnostics.complete(_request(), output_schema=DiagnosticProposal)

    observation = completion.observation
    assert observation.request_to_first_delta_ms == 5
    assert observation.request_to_completion_ms == 20
    assert observation.content_deltas == 2
    assert observation.role_only_deltas == 1
    assert observation.terminated is True
    assert observation.termination == "done"
    assert clock.calls == 3
    assert completion.result.output == DiagnosticProposal(
        headline="synthetic", items=("delta", "stream")
    )
    assert observation.usage is not None
    assert observation.usage.input_tokens == 5
    assert observation.usage.cached_input_tokens == 1
    assert completion.result.usage == Usage(
        input_tokens=5, output_tokens=2, cost=None, unknown=True
    )


def test_role_only_empty_reasoning_and_heartbeat_events_do_not_count_as_the_first_delta(
    tmp_path: Path,
) -> None:
    """Role, empty, reasoning and heartbeat events are counted, never read as the first delta."""
    _write_prompt(tmp_path, "analysis")
    provider = DiagnosticProvider(
        streams=[
            _sse_response(
                [
                    _delta_event({"role": "assistant"}),
                    "",
                    ": keep-alive",
                    "",
                    "event: message",
                    _delta_event({"content": ""}),
                    _delta_event({"reasoning_content": f"thinking {REDACTION_MARKER}"}),
                    _delta_event({"reasoning": "more reasoning"}),
                    _text_event(json.dumps(dict(ANSWER))),
                ]
            )
        ]
    )
    gateway = _probed_gateway(provider, tmp_path)
    diagnostics, _ = _diagnostic(gateway, 0, 9_000_000, 30_000_000)

    completion = diagnostics.complete(_request(), output_schema=DiagnosticProposal)

    observation = completion.observation
    assert observation.request_to_first_delta_ms == 9
    assert observation.request_to_completion_ms == 30
    assert observation.content_deltas == 1
    assert observation.role_only_deltas == 1
    assert observation.empty_deltas == 1
    assert observation.reasoning_deltas == 2
    assert observation.unsupported_deltas == 0
    assert observation.terminated is True


def test_a_stream_without_any_content_delta_reports_none_not_zero(tmp_path: Path) -> None:
    """A stream that never delivers answer text has no TTFT figure and produces no result."""
    _write_prompt(tmp_path, "analysis")
    provider = DiagnosticProvider(
        streams=[
            _sse_response(
                [
                    _delta_event({"role": "assistant"}),
                    _delta_event({"reasoning_content": "reasoning only"}),
                ]
            )
        ]
    )
    gateway = _probed_gateway(provider, tmp_path)
    diagnostics, _ = _diagnostic(gateway, 0, 40_000_000)

    with pytest.raises(ModelGatewayError) as caught:
        diagnostics.complete(_request(), output_schema=DiagnosticProposal)

    observation = diagnostics.last_observation
    assert observation is not None
    assert observation.request_to_first_delta_ms is None
    assert observation.request_to_completion_ms == 40
    assert observation.content_deltas == 0
    assert observation.terminated is True
    assert observation.termination == "done"
    assert dict(caught.value.details)["failure_kind"] == "json_syntax"
    assert caught.value.code is ErrorCode.INVALID_MODEL_OUTPUT


def test_the_assembled_text_runs_through_the_same_strict_validation(tmp_path: Path) -> None:
    """Split deltas reassemble into a validated proposal, and a schema violation raises typed."""
    _write_prompt(tmp_path, "analysis")
    answer = json.dumps(dict(ANSWER))
    provider = DiagnosticProvider(
        streams=[
            _sse_response([_text_event(answer[:15]), _text_event(answer[15:])]),
            _sse_response([_text_event(json.dumps({"headline": "synthetic", "extra": True}))]),
        ]
    )
    gateway = _probed_gateway(provider, tmp_path)
    diagnostics, _ = _diagnostic(gateway, 0, 1_000_000, 2_000_000)

    completion = diagnostics.complete(_request(), output_schema=DiagnosticProposal)

    assert completion.result.output == DiagnosticProposal(
        headline="synthetic", items=("delta", "stream")
    )
    assert completion.result.usage == Usage(unknown=True)
    with pytest.raises(ModelGatewayError) as caught:
        diagnostics.complete(_request(), output_schema=DiagnosticProposal)
    details = dict(caught.value.details)
    assert details["failure_kind"] == "schema"
    assert details["attempts"] == 1
    assert details["output_schema"] == "DiagnosticProposal"
    assert caught.value.code is ErrorCode.INVALID_MODEL_OUTPUT


def test_a_partial_or_truncated_stream_never_yields_a_result(tmp_path: Path) -> None:
    """Partial, valid-looking JSON that ends without a sentinel raises instead of committing."""
    _write_prompt(tmp_path, "analysis")
    truncated = json.dumps(dict(ANSWER))[:-6]
    provider = DiagnosticProvider(streams=[_sse_response([_text_event(truncated)], sentinel=False)])
    gateway = _probed_gateway(provider, tmp_path)
    diagnostics, _ = _diagnostic(gateway, 0, 3_000_000, 7_000_000)

    with pytest.raises(ModelGatewayError) as caught:
        diagnostics.complete(_request(), output_schema=DiagnosticProposal)

    observation = diagnostics.last_observation
    assert observation is not None
    assert observation.content_deltas == 1
    assert observation.terminated is False
    assert observation.termination == "eof"
    assert observation.request_to_first_delta_ms == 3
    assert dict(caught.value.details)["failure_kind"] == "json_syntax"


def test_a_terminal_chunk_without_usage_reports_unknown_usage(tmp_path: Path) -> None:
    """A terminal chunk with no usage document leaves usage `None`, never a zeroed record."""
    _write_prompt(tmp_path, "analysis")
    provider = DiagnosticProvider(streams=[_sse_response([_text_event(json.dumps(dict(ANSWER)))])])
    gateway = _probed_gateway(provider, tmp_path)
    diagnostics, _ = _diagnostic(gateway, 0, 1_000_000, 2_000_000)

    completion = diagnostics.complete(_request(), output_schema=DiagnosticProposal)

    assert completion.observation.usage is None
    assert completion.result.usage == Usage(unknown=True)
    assert completion.result.usage.input_tokens is None
    assert completion.result.usage.output_tokens is None
    unobserved = ProviderUsage.unreported()
    assert unobserved.input_tokens is None
    assert unobserved.cached_input_tokens is None


def test_duplicate_per_chunk_usage_is_read_once_from_the_terminal_chunk(tmp_path: Path) -> None:
    """Per-chunk duplicate usage is read once, from the last document, and never summed."""
    _write_prompt(tmp_path, "analysis")
    provider = DiagnosticProvider(
        streams=[
            _sse_response(
                [
                    _text_event(json.dumps(dict(ANSWER))),
                    _usage_event({"prompt_tokens": 4, "completion_tokens": 1}),
                    _usage_event(REPORTED_USAGE),
                ]
            )
        ]
    )
    gateway = _probed_gateway(provider, tmp_path)
    diagnostics, _ = _diagnostic(gateway, 0, 1_000_000, 2_000_000)

    completion = diagnostics.complete(_request(), output_schema=DiagnosticProposal)

    assert completion.observation.usage is not None
    assert completion.observation.usage.input_tokens == 5
    assert completion.observation.usage.output_tokens == 2
    assert completion.result.usage.input_tokens == 5
    assert completion.result.usage.output_tokens == 2


def test_a_non_event_stream_response_is_malformed(tmp_path: Path) -> None:
    """A JSON body, and a body whose first non-blank line is not `data:`, are both refused."""
    _write_prompt(tmp_path, "analysis")
    provider = DiagnosticProvider(
        streams=[
            httpx.Response(200, json={"choices": [{"message": {"content": "synthetic"}}]}),
            httpx.Response(
                200,
                content=b"event: message\ndata: {}\n\n",
                headers={"content-type": "text/event-stream"},
            ),
        ]
    )
    gateway = _probed_gateway(provider, tmp_path)
    diagnostics, _ = _diagnostic(gateway, 0, 1_000_000, 1_000_000, 1_000_000)

    for _ in range(2):
        with pytest.raises(LiveProviderError) as caught:
            diagnostics.complete(_request(), output_schema=DiagnosticProposal)
        error = caught.value
        assert error.kind is LiveFailureKind.MALFORMED_RESPONSE
        assert error.code is ErrorCode.PROVIDER_UNAVAILABLE
        assert error.status == 200
        assert error.retryable is False
        observation = diagnostics.last_observation
        assert observation is not None
        assert observation.terminated is False
        assert observation.termination == "malformed"
        assert observation.request_to_first_delta_ms is None
        assert observation.content_deltas == 0


def test_a_read_that_exceeds_the_timeout_fails_with_the_timeout_kind_and_no_result(
    tmp_path: Path,
) -> None:
    """A stalled read is a redacted TIMEOUT failure with no result and no first-delta figure."""
    _write_prompt(tmp_path, "analysis")
    provider = DiagnosticProvider(
        streams=[_timed_out_response([_delta_event({"role": "assistant"})])]
    )
    gateway = _probed_gateway(provider, tmp_path)
    diagnostics, _ = _diagnostic(gateway, 0, 12_000_000)

    with pytest.raises(LiveProviderError) as caught:
        diagnostics.complete(_request(), output_schema=DiagnosticProposal)

    error = caught.value
    assert error.kind is LiveFailureKind.TIMEOUT
    assert error.code is ErrorCode.PROVIDER_UNAVAILABLE
    assert error.status == 200
    assert error.retryable is False
    assert "synthetic read timeout" not in str(error)
    assert "synthetic read timeout" not in repr(error)
    observation = diagnostics.last_observation
    assert observation is not None
    assert observation.terminated is False
    assert observation.termination == "timeout"
    assert observation.request_to_first_delta_ms is None
    assert observation.request_to_completion_ms == 12


def test_the_observation_carries_no_prompt_delta_text_or_credential(tmp_path: Path) -> None:
    """The observation holds counts, durations and closed values only; no text field exists."""
    _write_prompt(tmp_path, "analysis")
    answer = {"headline": f"headline {REDACTION_MARKER}", "items": [f"item {REDACTION_MARKER}"]}
    provider = DiagnosticProvider(streams=[_sse_response([_text_event(json.dumps(answer))])])
    gateway = _probed_gateway(provider, tmp_path)
    diagnostics, _ = _diagnostic(gateway, 0, 1_000_000, 2_000_000)

    completion: DiagnosticCompletion[DiagnosticProposal] = diagnostics.complete(
        _request(), output_schema=DiagnosticProposal
    )

    rendered = repr(completion.observation) + str(completion.observation)
    for marker in (REDACTION_MARKER, SYNTHETIC_CREDENTIAL, LIVE_BASE_URL, "Bearer "):
        assert marker not in rendered
    assert {item.name for item in fields(StreamObservation)} == {
        "request_to_first_delta_ms",
        "request_to_completion_ms",
        "content_deltas",
        "empty_deltas",
        "role_only_deltas",
        "reasoning_deltas",
        "unsupported_deltas",
        "usage",
        "terminated",
        "termination",
        "reasoning_effort",
        "probe_mode",
    }
    assert completion.observation.termination in TERMINATIONS
    # The assembled text did reach validation, so the marker was read, not dropped.
    assert completion.result.output.headline == f"headline {REDACTION_MARKER}"

    refused = DiagnosticProvider(
        streams=[
            httpx.Response(
                200,
                content=f"not an event stream {REDACTION_MARKER}".encode(),
                headers={"content-type": "text/plain"},
            )
        ]
    )
    refused_gateway = _probed_gateway(refused, tmp_path)
    refused_diagnostics, _ = _diagnostic(refused_gateway, 0, 1_000_000)
    with pytest.raises(LiveProviderError) as caught:
        refused_diagnostics.complete(_request(), output_schema=DiagnosticProposal)
    error = caught.value
    assert REDACTION_MARKER not in str(error)
    assert REDACTION_MARKER not in repr(error)
    assert REDACTION_MARKER not in "".join(traceback.format_exception(error))
    assert REDACTION_MARKER not in str(refused_diagnostics.last_observation)


def test_no_production_module_selects_the_diagnostic_transport() -> None:
    """No api, engine or adapter module imports the diagnostic transport, so it is never default."""
    module_name = "inference_diagnostics"
    offenders: list[str] = []
    for tree in PRODUCTION_TREES:
        for path in tree.rglob("*.py"):
            if path.name == f"{module_name}.py":
                continue
            if module_name in path.read_text(encoding="utf-8"):
                offenders.append(path.relative_to(BACKEND_ROOT).as_posix())
    assert offenders == []
    assert (BACKEND_ROOT / "roleward" / "adapters" / "llm" / f"{module_name}.py").is_file()


def test_the_buffered_gateway_behaviour_is_unchanged(tmp_path: Path) -> None:
    """The buffered path sends no streaming member and keeps its result and failure envelope."""
    _write_prompt(tmp_path, "analysis")
    provider = DiagnosticProvider(buffered=[_completion_response(ANSWER)])
    gateway = _probed_gateway(provider, tmp_path)

    result = gateway.generate("analysis", SYNTHETIC_CONTEXT, DiagnosticProposal, LIMITS)

    assert result.output == DiagnosticProposal(headline="synthetic", items=("delta", "stream"))
    assert result.prompt_version == "v1"
    assert result.model_version == LIVE_MODEL
    assert result.repairs == 0
    assert result.usage == Usage(input_tokens=5, output_tokens=2, cost=None, unknown=True)
    buffered_body = _request_document(provider.generation_requests()[0])
    assert "stream" not in buffered_body
    assert "stream_options" not in buffered_body
    assert buffered_body["max_tokens"] == 256

    provider.generation_status = 401
    provider.generation_body = f"provider detail {REDACTION_MARKER}"
    with pytest.raises(LiveProviderError) as caught:
        gateway.generate("analysis", SYNTHETIC_CONTEXT, DiagnosticProposal, LIMITS)

    error = caught.value
    assert error.kind is LiveFailureKind.AUTHENTICATION
    assert error.code is ErrorCode.PROVIDER_UNAVAILABLE
    assert error.status == 401
    assert error.retryable is False
    assert REDACTION_MARKER not in str(error)
    assert REDACTION_MARKER not in repr(error)
    assert len(provider.generation_requests()) == 2
