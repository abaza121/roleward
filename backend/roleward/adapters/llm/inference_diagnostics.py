"""Measure the provider's own first answer delta without letting a delta become an answer (INF-C03).

`LiveGateway` buffers one Chat Completions response, so a receipt can show how long a call took but
not how long the provider took to start answering: a slow provider and a slow application path look
identical. This module is the opt-in streaming diagnostic plan §4 asks for. It sends the generation
request the buffered gateway sends with two added members (`stream` and
`stream_options.include_usage`), reads the provider's Server-Sent Events, and publishes a text-free
`StreamObservation`: request-to-first-non-empty-content-delta, request-to-completion, per-kind delta
counts and the terminal chunk's usage.

Four rules keep it a measurement rather than a second production path.

* **A delta is never an answer.** Content deltas are concatenated in arrival order and the assembled
  text runs through the adapter's own strict validation (`live.validate_completion_text`). Tokens
  arriving, even
  JSON-shaped ones, never produce a `ModelResult`; only a validated proposal does. A stream that
  ends with partial or schema-invalid text raises the same failure the buffered path raises
  (`ModelGatewayError` with `INVALID_MODEL_OUTPUT`), and the text is never attached to it.
* **Unobserved is `None`, never zero.** A provider that never sends a content delta leaves
  `request_to_first_delta_ms` at `None`, and a terminal chunk without a usage document leaves
  `usage` at `None` rather than a zeroed record, so a report can tell "not measured" from "measured
  as zero" (T30). The clock is injected, monotonic and read in integer nanoseconds; a duration is
  the whole-millisecond part of a difference, never a wall-clock age.
* **The observation carries no text.** It has no field for a prompt, a delta, a URL, a credential or
  a provider message. The only provider-derived value is `ProviderUsage`, which holds integers and a
  provider-reported cost, and the only strings are closed vocabulary values. A failure is a
  redacted `LiveProviderError` with a closed kind.
* **It is never a default transport.** Nothing in production code imports this module: no setting,
  factory, route, worker or service selects it, and the buffered `LiveGateway` path is unchanged.
  A caller constructs it explicitly, which is why the benchmark cards (INF-C04, INF-C05) own the
  only construction sites and the report row.

Reasoning policy is published data, never an assumption
-------------------------------------------------------
Plan §4 compares the provider's default reasoning policy with an explicit `low` profile on the same
input, prompt and ceiling, and only when the provider documents and verifies the setting. This
module carries that policy: `ReasoningProfile` states per model and profile whether the provider
documents support and whether a capability probe measured it, and `REASONING_PROFILES` publishes
the recorded pairs as plain data, so no request sends a member because a deployment hoped it would
be accepted. `default` omits the member entirely; `low` sends it only from a profile that documents
and verifies support, and a request for any other profile raises a redacted `LiveProviderError`
with a closed kind before a transport is opened. A published profile a test can replace is what
makes that gate provable without a network.

The member a profile adds reaches the provider through `ReasoningBodyTransport`, the one additive
seam this module asks an adapter for: `LiveGateway.open_diagnostic_stream` sends the buffered body
with only the streaming members and has no argument for another one. No adapter implements the seam
yet, so a `low` request against a gateway without one refuses rather than measuring the provider's
default under a `low` label.

A stream is read as Server-Sent Events: `data:` lines carry JSON chunks, and comments (`:`), blank
lines, `event:`/`id:`/`retry:` fields, heartbeats and the `[DONE]` sentinel are protocol, not answer
text. Role-only deltas, empty-string content and provider reasoning fields are counted and ignored
for the first-delta figure, because none of them is visible answer content.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final, Literal, Protocol, cast

import httpx

from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.ports.model_gateway import (
    FailureKind,
    GenerationLimits,
    ModelGatewayError,
    ModelResult,
)

from . import live
from .live import (
    DiagnosticStreamAttempt,
    LiveFailureKind,
    LiveGateway,
    LiveProviderError,
    ProviderUsage,
)

#: Whole milliseconds in one clock tick, matching the inference report's monotonic clock unit.
NANOSECONDS_PER_MILLISECOND: Final[int] = 1_000_000

#: The one media type a diagnostic stream accepts; a buffered JSON body is a refused transport.
EVENT_STREAM_MEDIA_TYPE: Final[str] = "text/event-stream"

#: Server-Sent Events field whose value carries a chunk.
DATA_PREFIX: Final[str] = "data:"

#: The documented end-of-stream sentinel; a stream that never sends it ended at EOF.
DONE_SENTINEL: Final[str] = "[DONE]"

#: Delta members carrying provider reasoning text, which is never visible answer content.
REASONING_FIELDS: Final[tuple[str, ...]] = ("reasoning", "reasoning_content")

#: Delta members carrying a tool invocation, which this diagnostic cannot assemble into text.
TOOL_FIELDS: Final[tuple[str, ...]] = ("tool_calls", "function_call")

#: Clock the diagnostic reads: integer nanoseconds of a monotonic source, never a wall clock.
type Clock = Callable[[], int]

#: Closed vocabulary of the ways one diagnostic stream can end.
type Termination = Literal["done", "eof", "timeout", "malformed", "unsupported_delta"]

#: Every value :data:`Termination` allows, so a test can prove the field carries no free text.
TERMINATIONS: Final[frozenset[Termination]] = frozenset(
    {"done", "eof", "timeout", "malformed", "unsupported_delta"}
)

#: Closed reasoning policy one diagnostic request may ask a provider for.
#:
#: `default` is the provider's own policy: the request carries no reasoning member at all. `low`
#: sends the provider's documented low-effort member, and only from a profile that documents and
#: verifies support, because an unsupported value would be refused by the provider or ignored.
type ReasoningEffort = Literal["default", "low"]

#: Every value :data:`ReasoningEffort` allows, for a runtime membership check.
REASONING_EFFORTS: Final[tuple[ReasoningEffort, ...]] = ("default", "low")

#: The provider's documented reasoning member; a `low` profile is the only value this module sends.
REASONING_EFFORT_MEMBER: Final[str] = "reasoning_effort"

#: Closed statement of how one reasoning profile's support is known.
#:
#: `probe_measured` means a capability probe measured the provider accepting the member and the
#: measurement is recorded, `documented_only` means only the provider's documentation states it,
#: `not_required` means the profile sends no member so nothing has to be supported, and
#: `unmeasured` means neither documentation nor a probe establishes support, which is a refusal.
type ProbeMode = Literal["probe_measured", "documented_only", "not_required", "unmeasured"]

#: Every value :data:`ProbeMode` allows, for a runtime membership check.
PROBE_MODES: Final[frozenset[ProbeMode]] = frozenset(
    {"probe_measured", "documented_only", "not_required", "unmeasured"}
)

#: Provider model the published reasoning profile describes (D-19, ADR-013).
#:
#: The adapter records whatever identifier a deployment configures; this constant names the pinned
#: Deploy model the repository's evidence was gathered against, so the published facts belong to a
#: model rather than to "the provider" in general. A deployment configured with another model must
#: publish its own profile; an unpublished model supports `default` only.
DOCUMENTED_REASONING_MODEL: Final[str] = "zai-org/glm-5.3-flash"


@dataclass(frozen=True, slots=True)
class ReasoningProfile:
    """Published support facts for one provider model and one reasoning policy.

    A profile is data rather than a decision taken at call time, because plan §4 compares an
    explicit `low` effort only when the provider documents it and a measurement verifies it. The
    record states both facts separately: documentation alone is not verification, and a probe is
    only meaningful for a member the provider documents. `default` needs neither, because it sends
    no member and therefore asks the provider for nothing beyond its own policy.

    Attributes:
        model: Provider model identifier the facts belong to, as the adapter records it.
        effort: The reasoning policy these facts describe.
        documented: Whether the provider's own documentation states support for this profile.
        verified: Whether a capability probe measured the provider accepting the member.
        probe_mode: How this support is known, from the closed :data:`ProbeMode` vocabulary.
    """

    model: str
    effort: ReasoningEffort
    documented: bool
    verified: bool
    probe_mode: ProbeMode

    @property
    def supported(self) -> bool:
        """Report whether the provider both documents and verifies this profile.

        Returns:
            True only when both facts hold, so an undocumented or unverified profile is refused
            rather than tried and hoped for.
        """
        return self.documented and self.verified

    def body_members(self) -> Mapping[str, str]:
        """Return the request-body members this profile adds to one generation request.

        Returns:
            An empty mapping for `default`, which omits the member entirely, and the one
            documented member for `low`. The mapping is the whole difference between the two
            requests, so a test can assert it without reading a provider body.
        """
        if self.effort == "default":
            return {}
        return {REASONING_EFFORT_MEMBER: self.effort}


#: Published reasoning profiles, keyed by model and effort: the data a gate reads and a test edits.
#:
#: Only a profile that sends a member needs an entry. The pinned Deploy model's `low` profile is
#: documented by the provider and was measured as accepted by the LIVE.05/LIVE.06 capability probe
#: (`docs/evidence/i2/internal-0/README.md`, finding F-LIVE-02), which is what makes `verified` true
#: rather than assumed. Replacing this mapping is how a test adds or removes support with no network
#: and no credential.
REASONING_PROFILES: Mapping[tuple[str, ReasoningEffort], ReasoningProfile] = MappingProxyType(
    {
        (DOCUMENTED_REASONING_MODEL, "low"): ReasoningProfile(
            model=DOCUMENTED_REASONING_MODEL,
            effort="low",
            documented=True,
            verified=True,
            probe_mode="probe_measured",
        ),
    }
)


def published_reasoning_profile(model: str, effort: ReasoningEffort) -> ReasoningProfile:
    """Return the published profile for one model and reasoning policy.

    Args:
        model: Provider model identifier the adapter records for the configured deployment.
        effort: Reasoning policy a request asks for.

    Returns:
        The published record, or a record stating that neither documentation nor a probe
        establishes support. `default` needs no published entry: it sends no member, so it is
        supported for every model by construction. An unpublished `low` profile is unsupported, so
        a caller refuses it instead of sending a member nobody verified.
    """
    if effort == "default":
        return ReasoningProfile(
            model=model,
            effort=effort,
            documented=True,
            verified=True,
            probe_mode="not_required",
        )
    published = REASONING_PROFILES.get((model, effort))
    if published is not None:
        return published
    return ReasoningProfile(
        model=model,
        effort=effort,
        documented=False,
        verified=False,
        probe_mode="unmeasured",
    )


class ReasoningBodyTransport(Protocol):
    """The additive seam a reasoning-profile diagnostic needs from an adapter.

    `LiveGateway.open_diagnostic_stream` sends the buffered generation body with the two streaming
    members and has no argument for another one, so `reasoning_effort` cannot travel through it.
    This protocol is the seam a `low` request needs: a transport that accepts the members a
    profile adds and sends them in the same request. No adapter implements it at this base, which
    is recorded rather than hidden: a `low` request without one refuses before a transport opens,
    so the provider's default policy is never measured under a `low` label.
    """

    def open_diagnostic_stream(
        self,
        task: str,
        context: str,
        limits: GenerationLimits,
        body_members: Mapping[str, object],
    ) -> DiagnosticStreamAttempt:
        """Open one streamed request carrying the given extra request-body members.

        Args:
            task: Task slug selecting the versioned prompt asset.
            context: Prompt-ready engine context. Untrusted data (T09): never parsed or logged.
            limits: Generation budget; the same ceiling the buffered call asks for.
            body_members: Members the reasoning profile adds to the buffered body.

        Returns:
            The unread response and the provenance its result would record.
        """
        ...


@dataclass(frozen=True, slots=True)
class StreamObservation:
    """What the streaming diagnostic observed; every unobserved figure is `None`, never zero.

    Attributes:
        request_to_first_delta_ms: Request to the first non-empty answer-content delta in whole
            milliseconds, or `None` when the stream delivered no content delta at all. `None` means
            "this stream could not show it"; zero would mean "the delta arrived within a
            millisecond", which is a real measurement.
        request_to_completion_ms: Request to the end of the stream, in whole milliseconds, whether
            the stream ended on its own terms or was aborted.
        content_deltas: Non-empty string content deltas read and assembled.
        empty_deltas: Deltas that carried no answer text: `content` absent, `null` or an
            empty string.
        role_only_deltas: Deltas that carried only the assistant role, as an opening chunk does.
        reasoning_deltas: Deltas that carried a provider reasoning field and no answer content.
        unsupported_deltas: Deltas this transport cannot assemble into text, such as a tool call or
            a non-string `content`. A stream that produces one is aborted rather than guessed at.
        usage: The provider's own usage figures from the last chunk that reported a usage document,
            or `None` when no chunk carried one. Never a zeroed record: an absent figure is `None`.
        terminated: True only when the stream's own `[DONE]` sentinel was read. A stream that closed
            at EOF, timed out or carried bytes this diagnostic refuses is not terminated.
        termination: How the stream ended, from the closed :data:`Termination` vocabulary.
        reasoning_effort: The reasoning policy the request actually asked for, so a receipt states
            the policy that was measured instead of assuming the provider's default.
        probe_mode: How the profile's support is known, from the closed :data:`ProbeMode`
            vocabulary. It says what evidence stands behind the policy, not what this call
            measured, and `usage` being `None` remains the measurement of usage availability.
    """

    request_to_first_delta_ms: int | None
    request_to_completion_ms: int
    content_deltas: int
    empty_deltas: int
    role_only_deltas: int
    reasoning_deltas: int
    unsupported_deltas: int
    usage: ProviderUsage | None
    terminated: bool
    termination: Termination
    reasoning_effort: ReasoningEffort
    probe_mode: ProbeMode


@dataclass(frozen=True, slots=True)
class DiagnosticCompletion[ProposalT: StrictModel]:
    """One diagnostic call's measurement and the validated result it also produced.

    The observation is the diagnostic deliverable; the result exists so a caller can prove the
    assembled text passed the same validation a production result passes, and is deliberately not
    a commit path. Nothing here may be written to authoritative state by this module.

    Attributes:
        observation: The text-free measurement, including the terminal usage figures.
        result: The validated proposal, built exactly as the buffered path builds one, with the
            terminal chunk's usage rendered as the port's `Usage` record.
    """

    observation: StreamObservation
    result: ModelResult[ProposalT]


@dataclass(frozen=True, slots=True)
class DiagnosticRequest:
    """The three inputs one diagnostic call reuses from the buffered generation, and its policy.

    The record exists so the streamed request is built from the same members the buffered request is
    built from, rather than from a second, drifting description of a generation.

    Attributes:
        task: Task slug selecting the versioned prompt asset, in the prompt tree's grammar.
        context: Prompt-ready engine context. Untrusted data (T09): it becomes the request's one
            user message and is never parsed, counted, logged or echoed.
        limits: Generation budget; only `max_output_tokens` reaches the request, as the same ceiling
            the buffered call sends.
        reasoning_effort: Reasoning policy the call asks for. `default` omits the provider member
            entirely; `low` adds it, and only from a profile that documents and verifies support.
    """

    task: str
    context: str
    limits: GenerationLimits
    reasoning_effort: ReasoningEffort = "default"


@dataclass(slots=True)
class _Tally:
    """Mutable running state of one stream, frozen into a `StreamObservation` when it ends.

    The readers that classify a delta all need the same counters, so they share this record instead
    of threading seven values through every call. It is internal and never leaves one `complete`
    call: `observation` is what escapes, and it has no mutable field.

    Attributes:
        started_ns: Clock reading taken immediately before the request was sent.
        clock: The injected monotonic clock, read for the first content delta and the end.
        parts: Content deltas in arrival order; the assembled text is their concatenation.
        first_delta_ns: Clock reading at the first non-empty content delta, or `None`.
        content_deltas: Count of non-empty content deltas.
        empty_deltas: Count of deltas carrying no answer text.
        role_only_deltas: Count of role-only opening deltas.
        reasoning_deltas: Count of reasoning-only deltas.
        unsupported_deltas: Count of deltas this transport cannot assemble.
        usage: Usage document of the last chunk that carried one, or `None`.
        terminated: Whether the `[DONE]` sentinel was read.
        termination: How the stream ended.
        reasoning_effort: Reasoning policy the request asked for, carried into the observation.
        probe_mode: How the resolved profile's support is known, carried into the observation.
    """

    started_ns: int
    clock: Clock
    reasoning_effort: ReasoningEffort
    probe_mode: ProbeMode
    parts: list[str] = field(default_factory=list[str])
    first_delta_ns: int | None = None
    content_deltas: int = 0
    empty_deltas: int = 0
    role_only_deltas: int = 0
    reasoning_deltas: int = 0
    unsupported_deltas: int = 0
    usage: ProviderUsage | None = None
    terminated: bool = False
    termination: Termination = "eof"

    def elapsed_ms(self, reading: int) -> int:
        """Return the whole-millisecond duration from the request start to one clock reading.

        Args:
            reading: A clock reading taken after :attr:`started_ns`.

        Returns:
            The whole-millisecond part of the difference, so a figure is never a rounded guess.

        Raises:
            ValueError: If the reading precedes the request start, because a monotonic clock cannot
                do that and a silently negative duration would be worse than a failed run.
        """
        difference = reading - self.started_ns
        if difference < 0:
            raise ValueError("the injected clock went backwards during a diagnostic stream")
        return difference // NANOSECONDS_PER_MILLISECOND

    def observation(self) -> StreamObservation:
        """Freeze the tally into the text-free observation a caller publishes.

        Returns:
            The observation, with the completion figure read from the clock now. A first delta that
            never arrived stays `None` rather than becoming zero.
        """
        return StreamObservation(
            request_to_first_delta_ms=(
                None if self.first_delta_ns is None else self.elapsed_ms(self.first_delta_ns)
            ),
            request_to_completion_ms=self.elapsed_ms(self.clock()),
            content_deltas=self.content_deltas,
            empty_deltas=self.empty_deltas,
            role_only_deltas=self.role_only_deltas,
            reasoning_deltas=self.reasoning_deltas,
            unsupported_deltas=self.unsupported_deltas,
            usage=self.usage,
            terminated=self.terminated,
            termination=self.termination,
            reasoning_effort=self.reasoning_effort,
            probe_mode=self.probe_mode,
        )


@dataclass(frozen=True, slots=True)
class _Delta:
    """One chunk's delta classified into the observation's closed counters.

    Attributes:
        kind: Which counter the delta belongs to, or `"absent"` for a chunk that carries no delta at
            all (a usage-only chunk, or one whose choice holds only a finish reason).
        content: The answer text of a `"content"` delta; empty for every other kind.
    """

    kind: Literal["absent", "content", "empty", "role_only", "reasoning", "unsupported"]
    content: str = ""


def _chunk_document(payload: str) -> Mapping[str, object] | None:
    """Parse one SSE data payload as a JSON object.

    Args:
        payload: The text after a `data:` field. Untrusted provider output.

    Returns:
        The chunk as a mapping, or `None` when the payload is not a JSON object. The payload itself
        is never returned, logged or attached to an error.
    """
    try:
        parsed: object = json.loads(payload)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    return cast("dict[str, object]", parsed)


def _is_event_stream(response: httpx.Response) -> bool:
    """Report whether one response declares the event-stream media type.

    Args:
        response: The provider's response, before it is read.

    Returns:
        True when the `content-type` media type is `text/event-stream`, whatever parameters follow
        it. A buffered JSON body is therefore refused instead of being read as a stream.
    """
    declared: str = response.headers.get("content-type", "")
    media_type = declared.split(";", 1)[0].strip().lower()
    return media_type == EVENT_STREAM_MEDIA_TYPE


def _data_payload(line: str) -> str | None:
    """Return the payload of one stripped SSE line, or `None` when the line carries no data.

    Args:
        line: One stripped, non-blank line of a Server-Sent Events body.

    Returns:
        The text after the `data:` field, or `None` for a comment, an `event:`, `id:` or `retry:`
        field, or a field this diagnostic does not read. Ignoring them is what keeps a heartbeat or
        a named event from being counted as an answer delta.
    """
    if line.startswith(DATA_PREFIX):
        return line[len(DATA_PREFIX) :].strip()
    return None


def _first_choice(document: Mapping[str, object]) -> Mapping[str, object] | None:
    """Return `choices[0]` of one chunk, or `None` when the chunk carries no choice.

    Args:
        document: One parsed stream chunk.

    Returns:
        The first choice, or `None` for the usage-only chunk a stream may end with. Only the first
        choice is read: a Chat Completions stream numbers it 0 and one request produces one answer.
    """
    choices = document.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    first = cast("list[object]", choices)[0]
    if not isinstance(first, dict):
        return None
    return cast("dict[str, object]", first)


def _classified(choice: Mapping[str, object]) -> _Delta:
    """Classify one streamed choice's delta by what a first-delta measurement may count.

    Precedence matters and is the contract: a delta that carries non-empty answer content counts as
    content even when a provider also attached reasoning to it, reasoning is read before the role so
    a reasoning chunk is never mistaken for the opening role chunk, and anything the transport
    cannot turn into text is reported as unsupported rather than assembled.

    Args:
        choice: One `choices[0]` object from a parsed chunk.

    Returns:
        The classified delta. `"absent"` means the chunk carried no delta at all.
    """
    if "delta" not in choice:
        return _Delta(kind="absent")
    delta_value = choice["delta"]
    if not isinstance(delta_value, dict):
        return _Delta(kind="unsupported")
    delta = cast("dict[str, object]", delta_value)
    content = delta.get("content")
    if isinstance(content, str) and content:
        return _Delta(kind="content", content=content)
    if any(member in delta for member in TOOL_FIELDS):
        return _Delta(kind="unsupported")
    if any(member in delta for member in REASONING_FIELDS):
        return _Delta(kind="reasoning")
    if content is None and "role" in delta:
        return _Delta(kind="role_only")
    if content is None or isinstance(content, str):
        # No content at all, an explicit null, or the empty string: a delta with nothing to read.
        return _Delta(kind="empty")
    return _Delta(kind="unsupported")


def _failure_text(kind: LiveFailureKind) -> str:
    """Render the closed, text-free summary one diagnostic failure carries.

    Args:
        kind: Closed reason code the failure records.

    Returns:
        A sentence naming only the transport condition. No prompt, delta, header, URL or provider
        message can reach it, because none of them is an argument.
    """
    match kind:
        case LiveFailureKind.TIMEOUT:
            return "the diagnostic stream exceeded the configured read timeout before it ended"
        case LiveFailureKind.CONNECTION:
            return "the diagnostic stream lost its connection before it ended"
        case _:
            return "the diagnostic stream was not a Server-Sent Events completion it can assemble"


def _invalid_stream_output[ProposalT: StrictModel](
    task: str,
    prompt_version: str,
    output_schema: type[ProposalT],
    failure_kind: FailureKind,
) -> ModelGatewayError:
    """Build the port's invalid-output failure for an assembled stream that failed validation.

    Args:
        task: Task slug whose prompt produced the stream.
        prompt_version: Prompt version directory the request used.
        output_schema: Strict proposal model the assembled text did not satisfy.
        failure_kind: Which step refused the text: JSON syntax or the strict schema.

    Returns:
        The typed failure with only the port's allowlisted, engine-chosen details. The assembled
        text is not attached: a token never becomes an answer, and partial text never becomes an
        error detail either.
    """
    return ModelGatewayError(
        ErrorCode.INVALID_MODEL_OUTPUT,
        f"streamed model output for task {task!r} did not satisfy {output_schema.__name__} in one "
        f"diagnostic call at prompt version {prompt_version!r}",
        details={
            "task": task,
            "prompt_version": prompt_version,
            "output_schema": output_schema.__name__,
            "attempts": 1,
            "failure_kind": failure_kind,
        },
    )


class StreamingDiagnosticGateway:
    """One opt-in streaming call through the live gateway boundary, never a default transport.

    The gateway holds the live adapter and an injected clock and no state beyond the most recent
    observation. It sends one request per `complete` call, reads the provider's Server-Sent Events,
    and returns the measurement together with the one validated result the assembled text produced.

    The probe gate, endpoint, headers, timeout, model, output ceiling and budget check all come from
    `LiveGateway.open_diagnostic_stream`, so this class cannot drift from the buffered request. It
    cannot repair either: a diagnostic measures one call, so a stream whose assembled text fails
    validation raises instead of spending a second call on a repair.

    Reasoning policy is resolved before any transport is opened. A `low` request is measured only
    from a profile that documents and verifies support, and only through a
    :class:`ReasoningBodyTransport`, because the merged stream seam cannot carry the member. A
    gateway without that seam refuses a `low` request instead of measuring the provider's default
    under a `low` label.

    Attributes:
        last_observation: The observation of the most recent call, including one that raised, so a
            failed measurement is still publishable.
    """

    def __init__(
        self,
        *,
        gateway: LiveGateway,
        clock: Clock,
        reasoning_transport: ReasoningBodyTransport | None = None,
    ) -> None:
        """Bind one live gateway, the monotonic clock a measurement reads and the member seam.

        Args:
            gateway: The live adapter whose request builder, endpoint, headers, timeout, model,
                ceiling and probe gate the stream reuses. Its buffered methods stay untouched and
                are not called here.
            clock: Injected monotonic clock returning integer nanoseconds. It is read once before
                the request, once at the first content delta and once at the end, so a test supplies
                a fake clock and the same sequence always produces the same observation.
            reasoning_transport: Optional transport that can carry the request-body members a
                reasoning profile adds. `LiveGateway.open_diagnostic_stream` has no argument for
                them, so this stays `None` until an adapter implements
                :class:`ReasoningBodyTransport`; a `low` request then refuses before any transport
                opens.
        """
        self._gateway = gateway
        self._clock = clock
        self._reasoning_transport = reasoning_transport
        self._last_observation: StreamObservation | None = None

    @property
    def last_observation(self) -> StreamObservation | None:
        """Return the observation of the most recent call, including one that raised.

        A timed-out, malformed or refused stream raises, so its caller receives no
        `DiagnosticCompletion`; it reads the measurement here instead. The value is `None` before
        the first call and after a call that failed before any response existed.

        Returns:
            The last frozen observation, or `None`.
        """
        return self._last_observation

    def complete[ProposalT: StrictModel](
        self, request: DiagnosticRequest, *, output_schema: type[ProposalT]
    ) -> DiagnosticCompletion[ProposalT]:
        """Measure one streamed call and validate the text it assembled.

        Args:
            request: Task, untrusted context, budget and reasoning policy; the same inputs the
                buffered generation takes, so the two transports can be compared on matched calls.
            output_schema: Strict proposal model the assembled text must satisfy. A subclass check
                is not repeated here because `live.validate_completion_text` validates against the
                model itself and
                the annotation already requires a `StrictModel` subclass.

        Returns:
            The observation and the validated proposal. The observation is authoritative; the
            proposal is only a proposal and this module has no commit path.

        Raises:
            LiveProviderError: When the reasoning profile is not documented and verified, no
                transport can carry its member, the probe has not run or has measured the member as
                refused, the budget check refuses the call, the provider answers a non-2xx status,
                the body is not a Server-Sent Events completion, a delta cannot be assembled, or
                the read exceeds the configured timeout. Every one of them is redacted to a closed
                kind and a status.
            ModelGatewayError: `INVALID_MODEL_OUTPUT` when the assembled text is not JSON or does
                not satisfy the strict model. Token presence never produces a result.
            ValueError: If the budget exceeds Deploy's documented completion ceiling, or the
                injected clock goes backwards.
            MissingFixtureError: When the pinned prompt asset is absent.
        """
        self._last_observation = None
        profile = published_reasoning_profile(
            self._gateway.capabilities().model, request.reasoning_effort
        )
        # The profile gate runs before the clock and before any transport: an unsupported policy
        # must cost nothing, so no probe, request or budget check may happen first.
        self._require_profile(profile)
        request_started_ns = self._clock()
        attempt = self._open(request, profile)
        tally = _Tally(
            started_ns=request_started_ns,
            clock=self._clock,
            reasoning_effort=request.reasoning_effort,
            probe_mode=profile.probe_mode,
        )
        try:
            self._read(attempt.response, tally)
        finally:
            attempt.response.close()
        observation = tally.observation()
        # Published before validation so a stream whose text is refused still reports what it
        # measured: the timing and delta counts are observations, not a verdict on the output.
        self._last_observation = observation
        validated = live.validate_completion_text(output_schema, "".join(tally.parts))
        if isinstance(validated, str):
            raise _invalid_stream_output(
                request.task, attempt.prompt_version, output_schema, validated
            )
        usage = observation.usage if observation.usage is not None else ProviderUsage.unreported()
        return DiagnosticCompletion(
            observation=observation,
            result=ModelResult(
                output=validated,
                prompt_version=attempt.prompt_version,
                model_version=attempt.model_version,
                usage=usage.to_contract_usage(),
                repairs=0,
            ),
        )

    def _require_profile(self, profile: ReasoningProfile) -> None:
        """Refuse a reasoning profile the provider does not document, verify and measure.

        The published profile is the first gate: an undocumented or unverified `low` policy raises
        before a transport exists. The second gate is the process's own capability measurement,
        which can only strengthen the published fact: a probe that recorded the provider refusing
        the member wins over a documented profile, because plan §4 verifies the live configuration
        at run time rather than trusting documentation alone.

        Args:
            profile: Published profile the request resolved to.

        Raises:
            LiveProviderError: With the closed `PROBE_MISMATCH` kind when the profile is not
                supported or the cached probe measured the member as refused. The message names
                only closed values and the model identifier.
        """
        if profile.effort == "default":
            return
        if not profile.supported:
            raise LiveProviderError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                f"the published profile for model {profile.model!r} does not document and verify "
                f"the {profile.effort!r} reasoning policy; the diagnostic refused before opening a "
                "transport",
                kind=LiveFailureKind.PROBE_MISMATCH,
            )
        measured = self._gateway.probe_record
        if measured is not None and not measured.supports_reasoning_effort:
            raise LiveProviderError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                "the capability probe measured that the provider refuses the reasoning_effort "
                "field; the diagnostic refused rather than measuring the provider's default "
                "policy under another label",
                kind=LiveFailureKind.PROBE_MISMATCH,
            )

    def _open(
        self, request: DiagnosticRequest, profile: ReasoningProfile
    ) -> DiagnosticStreamAttempt:
        """Open one streamed request that asks for exactly the members its profile adds.

        Args:
            request: Task, untrusted context, budget and reasoning policy.
            profile: Published profile the request resolved to.

        Returns:
            The unread response and the provenance its result would record.

        Raises:
            LiveProviderError: With the closed `PROBE_MISMATCH` kind when the profile sends a
                member and no transport can carry it, so the provider's default policy is never
                measured under a `low` label.
        """
        members = profile.body_members()
        if not members:
            return self._gateway.open_diagnostic_stream(
                request.task, request.context, request.limits
            )
        transport = self._reasoning_transport
        if transport is None:
            raise LiveProviderError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                f"no diagnostic transport can carry the {profile.effort!r} reasoning member; the "
                "diagnostic refused rather than sending the provider's default policy",
                kind=LiveFailureKind.PROBE_MISMATCH,
            )
        return transport.open_diagnostic_stream(
            request.task, request.context, request.limits, members
        )

    def _read(self, response: httpx.Response, tally: _Tally) -> None:
        """Read one SSE response to its end, assembling content and counting what arrived.

        Args:
            response: The unread 2xx response the gateway opened.
            tally: Running state to fill; it is frozen by the caller after this returns or raises.

        Raises:
            LiveProviderError: When the body is not an event stream, its first non-blank line is not
                a `data:` line, a chunk or delta cannot be read, the read times out, or the
                connection fails. The tally is frozen into `last_observation` first.
        """
        status = response.status_code
        if not _is_event_stream(response):
            raise self._abort(tally, LiveFailureKind.MALFORMED_RESPONSE, "malformed", status)
        first_line_seen = False
        try:
            for line in response.iter_lines():
                stripped = line.strip()
                if not stripped:
                    continue
                if not first_line_seen:
                    first_line_seen = True
                    # A body that opens with a comment, a named event or HTML is not a completion
                    # stream, so it is refused before any line is believed.
                    if not stripped.startswith(DATA_PREFIX):
                        raise self._abort(
                            tally, LiveFailureKind.MALFORMED_RESPONSE, "malformed", status
                        )
                payload = _data_payload(stripped)
                if payload is None:
                    continue
                if payload == DONE_SENTINEL:
                    tally.terminated = True
                    tally.termination = "done"
                    return
                self._accept(payload, tally, status)
        except httpx.TimeoutException as exc:
            raise self._abort(tally, LiveFailureKind.TIMEOUT, "timeout", status) from exc
        except httpx.HTTPError as exc:
            # A stream that loses its connection ends at EOF without the sentinel: what arrived is
            # assembled and counted, and the failure says the connection, not the model, was cut.
            raise self._abort(tally, LiveFailureKind.CONNECTION, "eof", status) from exc

    def _accept(self, payload: str, tally: _Tally, status: int) -> None:
        """Read one data payload as a stream chunk and record what its delta carried.

        Args:
            payload: The text after one `data:` field.
            tally: Running state to update.
            status: HTTP status of the response, recorded on any failure raised here.

        Raises:
            LiveProviderError: When the payload is not a JSON chunk, or its delta is one this
                transport cannot assemble into answer text.
        """
        document = _chunk_document(payload)
        if document is None:
            raise self._abort(tally, LiveFailureKind.MALFORMED_RESPONSE, "malformed", status)
        # The last chunk that reports usage is the terminal figure: a provider that repeats usage on
        # every chunk is read once, never summed, and an earlier partial figure never leaks through.
        reported = live.reported_provider_usage(document)
        if reported is not None:
            tally.usage = reported
        choice = _first_choice(document)
        if choice is None:
            return
        delta = _classified(choice)
        match delta.kind:
            case "absent":
                return
            case "content":
                tally.content_deltas += 1
                if tally.first_delta_ns is None:
                    tally.first_delta_ns = tally.clock()
                tally.parts.append(delta.content)
            case "empty":
                tally.empty_deltas += 1
            case "role_only":
                tally.role_only_deltas += 1
            case "reasoning":
                tally.reasoning_deltas += 1
            case "unsupported":
                tally.unsupported_deltas += 1
                raise self._abort(
                    tally, LiveFailureKind.MALFORMED_RESPONSE, "unsupported_delta", status
                )

    def _abort(
        self,
        tally: _Tally,
        kind: LiveFailureKind,
        termination: Termination,
        status: int | None,
    ) -> LiveProviderError:
        """Freeze what the stream showed so far, publish it, and build the redacted failure.

        Args:
            tally: Running state of the aborted stream.
            kind: Closed reason code the failure records.
            termination: How the stream ended, from the closed vocabulary.
            status: HTTP status of the response the failure happened on, or `None`.

        Returns:
            The typed failure to raise. It carries a closed kind, a status and closed text only, so
            no delta, prompt, URL or provider message can reach a caller or a log.
        """
        tally.terminated = False
        tally.termination = termination
        self._last_observation = tally.observation()
        return LiveProviderError(
            ErrorCode.PROVIDER_UNAVAILABLE,
            _failure_text(kind),
            kind=kind,
            status=status,
            retryable=False,
        )
