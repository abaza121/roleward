"""Static and measured capability records the model gateway adapters report.

Technical Design section 5 requires a backend to state tested support for streaming, native JSON
schema or JSON mode, tool calls, token fields and context limits, because native structured output
is a capability rather than a guarantee. The scripted backend answers from committed fixtures, so
its record claims only that: no streaming, no provider-side JSON guarantee, no tool calls, no token
accounting of its own and no context window, because it never tokenises a prompt.

The live record is the opposite kind of object. ADR-013 and D-19 make the Deploy adapter *probe* its
compatibility rather than assume it: `LiveProbeRecord` is the measurement one bounded probe returns,
and `declared_live_capabilities` is the deliberately unproven record a gateway reports before that
probe runs. Keeping the two apart is what lets a caller tell a published fact (the D-19 context and
output ceilings) from a measured one (JSON mode, usage fields, streaming, developer role, reasoning
effort and `max_tokens` acceptance), and stops a mismatch from turning into a silent fallback.

Nothing here holds a credential, a prompt or a response body: a probe finding is a closed code,
and a `Capabilities` record names only the provider family and the resolved model identifier.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from roleward.engine.contracts.envelope import Usage
from roleward.engine.ports.model_gateway import Capabilities

#: The single capability record for the offline, fixture-backed backend.
#:
#: `supports_json_mode` stays False even though most fixtures hold JSON: one fixture is deliberately
#: malformed so the suite proves the repair path (T14), so no caller may assume parseable output.
SCRIPTED_CAPABILITIES: Final[Capabilities] = Capabilities(
    provider="fixture",
    model="scripted-fixture-v1",
    supports_streaming=False,
    supports_native_json_schema=False,
    supports_json_mode=False,
    supports_tool_calls=False,
    reports_token_usage=False,
    context_window_tokens=None,
    max_output_tokens=None,
    probed=False,
)

#: Provider family the live adapter records (D-19). Never a base URL or a credential.
LIVE_PROVIDER_NAME: Final[str] = "deploy"

#: Deploy's documented context window in tokens (D-19). A published fact, not a measurement.
DOCUMENTED_DEPLOY_CONTEXT_TOKENS: Final[int] = 1_000_000

DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS: Final[int] = 65_536
"""Owner-approved Deploy completion ceiling (ADR-013), verified by a live call on 2026-12-06.

Deploy published 16,384. LIVE.05 measured the pinned reasoning model spending the whole completion
budget on reasoning and returning empty visible content; LIVE.06 measured the same large prompt
answering at 64,000. The owner set 2^16 = 65,536: a power of two, larger than the datum that
answered, and confirmed by a live call rather than assumed from documentation.
"""


class ProbeFinding(StrEnum):
    """Closed, safe finding codes one live capability probe records (D-19).

    A finding says what the provider did **not** offer, so a deployment can be reviewed without a
    provider message, a response body or a model identifier reaching a log. The vocabulary is closed
    because findings are logged and reported; free-form provider text is never a finding.

    Attributes:
        JSON_MODE_UNSUPPORTED: The provider rejected or ignored a JSON-object response format.
        STREAMING_UNSUPPORTED: The provider rejected `stream` or returned no stream event.
        STREAM_USAGE_UNREPORTED: A stream completed without the requested usage chunk.
        DEVELOPER_ROLE_UNSUPPORTED: The provider rejected a `developer` message role.
        REASONING_EFFORT_UNSUPPORTED: The provider rejected the `reasoning_effort` field.
        MAX_TOKENS_UNSUPPORTED: The provider rejected the `max_tokens` field.
        TOKEN_USAGE_INCOMPLETE: A completion did not report both prompt and completion tokens.
        CACHED_INPUT_TOKENS_UNREPORTED: No completion reported cached prompt tokens.
    """

    JSON_MODE_UNSUPPORTED = "json_mode_unsupported"
    STREAMING_UNSUPPORTED = "streaming_unsupported"
    STREAM_USAGE_UNREPORTED = "stream_usage_unreported"
    DEVELOPER_ROLE_UNSUPPORTED = "developer_role_unsupported"
    REASONING_EFFORT_UNSUPPORTED = "reasoning_effort_unsupported"
    MAX_TOKENS_UNSUPPORTED = "max_tokens_unsupported"
    TOKEN_USAGE_INCOMPLETE = "token_usage_incomplete"
    CACHED_INPUT_TOKENS_UNREPORTED = "cached_input_tokens_unreported"


def declared_live_capabilities(model: str) -> Capabilities:
    """Return the documented but unmeasured live record for one resolved model.

    It is what `LiveGateway.capabilities` answers before a probe, so no caller can mistake a
    documented compatibility note for a measured one. Every feature flag is False and `probed` is
    False; only the two D-19 ceilings are populated, because they are published facts rather than
    assumptions about a feature.

    Args:
        model: Resolved model identifier the deployment configured.

    Returns:
        The declared record with `probed=False`.
    """
    return Capabilities(
        provider=LIVE_PROVIDER_NAME,
        model=model,
        supports_streaming=False,
        supports_native_json_schema=False,
        supports_json_mode=False,
        supports_tool_calls=False,
        reports_token_usage=False,
        context_window_tokens=DOCUMENTED_DEPLOY_CONTEXT_TOKENS,
        max_output_tokens=DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS,
        probed=False,
    )


@dataclass(frozen=True, slots=True)
class LiveProbeRecord:
    """The compatibility facts one bounded Deploy capability probe measured (D-19; ADR-013).

    The probe answers each question with its own tiny synthetic call, so a flag is True only when
    the provider accepted that request shape. A rejected optional feature is a recorded finding,
    not a silent fallback: the adapter omits a feature the record says is unsupported, and
    `max_tokens` being unsupported stops live work because an unbounded completion is not an
    option. The two D-19 token ceilings are documented facts; the probe does not spend a
    full-context call to measure them, and `probed` therefore marks the measured feature flags
    rather than those published numbers.

    Attributes:
        model: Resolved model identifier recorded for provenance; the configured identifier once the
            provider's reported identifier has been checked against it.
        supports_json_mode: The provider accepted a JSON-object response format and returned a JSON
            object.
        supports_streaming: The provider accepted `stream` and sent at least one data event.
        reports_stream_usage: The streamed completion carried its requested usage chunk.
        supports_developer_role: The provider accepted a `developer` message role.
        supports_reasoning_effort: The provider accepted the `reasoning_effort` field.
        supports_max_tokens: The provider accepted the `max_tokens` field.
        reports_prompt_tokens: A completion carried a prompt-token count.
        reports_completion_tokens: A completion carried a completion-token count.
        reports_cached_input_tokens: A completion carried a cached prompt-token count.
        usage: Aggregate usage of the probe's own calls, with unknown figures left unknown (T30).
            LIVE.02 records it against the shared ledger instead of treating a probe as free.
    """

    model: str
    supports_json_mode: bool
    supports_streaming: bool
    reports_stream_usage: bool
    supports_developer_role: bool
    supports_reasoning_effort: bool
    supports_max_tokens: bool
    reports_prompt_tokens: bool
    reports_completion_tokens: bool
    reports_cached_input_tokens: bool
    usage: Usage

    @property
    def reports_token_usage(self) -> bool:
        """Report whether both token figures were present on a probed completion.

        Returns:
            True only when prompt and completion tokens were both reported, because a partial
            figure cannot let a caller read a missing count as provider behaviour.
        """
        return self.reports_prompt_tokens and self.reports_completion_tokens

    @property
    def findings(self) -> tuple[ProbeFinding, ...]:
        """Return the closed findings this measurement implies, in a stable order.

        Returns:
            One finding per unsupported or unreported capability; empty for a fully capable backend.
        """
        findings: list[ProbeFinding] = []
        if not self.supports_json_mode:
            findings.append(ProbeFinding.JSON_MODE_UNSUPPORTED)
        if not self.supports_streaming:
            findings.append(ProbeFinding.STREAMING_UNSUPPORTED)
        elif not self.reports_stream_usage:
            findings.append(ProbeFinding.STREAM_USAGE_UNREPORTED)
        if not self.supports_developer_role:
            findings.append(ProbeFinding.DEVELOPER_ROLE_UNSUPPORTED)
        if not self.supports_reasoning_effort:
            findings.append(ProbeFinding.REASONING_EFFORT_UNSUPPORTED)
        if not self.supports_max_tokens:
            findings.append(ProbeFinding.MAX_TOKENS_UNSUPPORTED)
        if not self.reports_token_usage:
            findings.append(ProbeFinding.TOKEN_USAGE_INCOMPLETE)
        if not self.reports_cached_input_tokens:
            findings.append(ProbeFinding.CACHED_INPUT_TOKENS_UNREPORTED)
        return tuple(findings)

    def to_capabilities(self) -> Capabilities:
        """Render this measurement as the port's capability record.

        Returns:
            The record with `probed=True`, the measured feature flags and the two published D-19
            ceilings. Native JSON schema and tool calls stay False: the probe asks for JSON object
            mode only and the adapter exposes no tools.
        """
        return Capabilities(
            provider=LIVE_PROVIDER_NAME,
            model=self.model,
            supports_streaming=self.supports_streaming,
            supports_native_json_schema=False,
            supports_json_mode=self.supports_json_mode,
            supports_tool_calls=False,
            reports_token_usage=self.reports_token_usage,
            context_window_tokens=DOCUMENTED_DEPLOY_CONTEXT_TOKENS,
            max_output_tokens=DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS,
            probed=True,
        )
