"""The Deploy live model gateway: OpenAI-compatible Chat Completions behind the port.

ADR-013 and D-19 authorise one live path for Roleward: the owner's Deploy endpoint, the approved
DeepSeek V4.1 Flash model and a credential supplied by the server environment. This module is that
path and nothing wider. `LiveGateway` implements `roleward.engine.ports.model_gateway` over the
already-pinned `httpx`, so the engine, the offline scripted adapter and this one share one contract
and the engine stays free of a transport dependency.

Five rules shape the adapter.

* **Probe, do not assume.** `probe` measures the provider's compatibility with its own bounded
  synthetic calls: JSON mode, the usage fields, streaming, the `developer` role, the
  `reasoning_effort` field and `max_tokens`. `LiveProbeRecord` records the measurement and a
  mismatch is a finding; a missing `max_tokens` field stops live work instead of quietly requesting
  an unbounded completion. `generate` refuses to run before the probe, so no live call can rest on a
  documented compatibility note that was never tested.
* **The key never leaves the process.** The credential is a `SecretStr`; only the request builder
  reads it, and only to place it in the `Authorization` header. No key, prompt or response text
  reaches a log record, an exception message, a traceback or an error detail. A provider failure is
  reduced to a closed `LiveFailureKind`, a closed `ErrorCode` and an HTTP status, and the provider's
  own error body is never read into an exception or a log line.
* **Bounded and honest about billing.** One `httpx` timeout covers every phase of a request, and at
  most one retry is made. A retry after an attempt that may already have been billed needs a fresh
  budget check: `before_call` is that seam, invoked before every attempt, and without it such an
  attempt is never retried. LIVE.02 installs the ledger check and the `on_usage` listener that
  records the actual spend, including cached prompt tokens. Unknown figures stay unknown, never zero
  (T30).
* **The engine owns truth.** A response is parsed and strictly validated against the caller's
  `StrictModel`; one repair is permitted when the caller's `GenerationLimits` allows it. A refused
  response is first reduced to a closed `RepairCategory`, so the one repair targets the rule that
  failed — malformed JSON, a missing field, inverted span bounds, a basis and priority
  disagreement, an identifier shape — instead of telling a model whose JSON decoded that it was
  not JSON. A second refusal is the port's `ModelGatewayError` with `INVALID_MODEL_OUTPUT`. The
  proposal is still only a proposal: this adapter has no commit path and the model never writes
  authoritative state.
* **Provisional streaming stays provisional.** The tutor stream replays one validated generation as
  provisional deltas and ends with the one terminal result (D-14). Provider SSE support is probed
  and recorded for the live transport work, but the tutor's single JSON response cannot be split
  into answer text without exposing JSON syntax, so no delta here is authoritative.

Reasoning policy is the minimum published effort, applied at generation. A reasoning model bills its
reasoning channel against the same completion budget, and an unbounded effort spends it: measured
analysis calls generated tens of thousands of reasoning tokens and one outran the provider link's
read window, so a review could never finish its stages. `generate` therefore sends the lowest value
the published reasoning vocabulary defines (`low`) whenever the probe measured the provider
accepting the member, and the closed `body_members` seam can still name another published value for
the inference benchmark's diagnostic arm. The diagnostic stream path itself still adds no reasoning
member of its own, and `none` is not sent: it is outside the published vocabulary this adapter
accepts, so widening it stays a recorded decision rather than a caller's request.

Prompt text comes from the same versioned tree the scripted adapter uses, selected by task slug and
prompt version. The engine's context is untrusted data (T09): it is placed after the prompt as one
user message and never parsed, logged or echoed.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path
from threading import Lock
from types import MappingProxyType, UnionType
from typing import Annotated, Final, Union, cast, get_args, get_origin
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.notebook import TutorProposal
from roleward.engine.ports.model_gateway import (
    PROMPT_VERSION_PATTERN,
    TASK_SLUG_PATTERN,
    Capabilities,
    FailureKind,
    GenerationLimits,
    ModelGatewayError,
    ModelResult,
    TutorStream,
    TutorStreamEvent,
    TutorStreamResult,
    TutorTextDelta,
)
from roleward.engine.runtime.errors import ErrorDetails, ProviderFailure
from roleward.engine.runtime.llm_pricing import (
    DEPLOY_DEEPSEEK_ALIASES,
    DEPLOY_DEEPSEEK_MODEL,
    is_deploy_endpoint,
)

from .capabilities import (
    DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS,
    LiveProbeRecord,
    declared_live_capabilities,
)
from .scripted import DEFAULT_PROMPT_VERSION, PROMPTS_ROOT, MissingFixtureError

_LOGGER = logging.getLogger(__name__)

#: Chat Completions path appended to the configured Deploy version base URL.
CHAT_COMPLETIONS_PATH: Final[str] = "/chat/completions"

#: Prompt asset name inside `tasks/<task>/<version>/`, matching the scripted adapter's tree.
PROMPT_FILENAME: Final[str] = "prompt.md"

#: Hard ceiling on transport retries: the card allows at most one.
MAX_LIVE_RETRIES: Final[int] = 1

#: Completion budget of one probe call. A reasoning model spends part of that budget on its
#: reasoning channel before it writes the answer, so a tiny ceiling can leave the visible content
#: empty; 512 tokens still costs a fraction of a cent and leaves room for the synthetic JSON answer.
PROBE_MAX_OUTPUT_TOKENS: Final[int] = 512

#: Largest response body the adapter will parse. A live completion is bounded by `max_tokens`; a
#: provider that returns more than this is answering with something other than a Chat Completions
#: object, so the response is refused rather than buffered without limit.
MAX_RESPONSE_BYTES: Final[int] = 4 * 1024 * 1024

#: Width in code points of one provisional tutor delta, matching the scripted replay contract.
DELTA_CHARS: Final[int] = 60

#: The engine's one streamed task (ADR-010).
STREAM_TASK: Final[str] = "tutor"

#: Synthetic probe prompts. They contain no learner content, no CV and no job advert.
PROBE_SYSTEM_PROMPT: Final[str] = (
    "You are a capability probe. Reply with exactly one JSON object and no other text."
)
PROBE_USER_PROMPT: Final[str] = 'Reply with {"ok": true}.'

#: The provider's documented reasoning member. `probe` measures the provider accepting it and the
#: opt-in `body_members` seam carries it; no default request includes it.
#:
#: The same names are published by the opt-in diagnostic module, which production code must not
#: import (the inference-diagnostics invariant test forbids even naming it), so the adapter keeps
#: its own copy here and `tests/adapters/test_live_gateway.py` proves the two copies agree. The
#: probe and the seam read these constants, so the adapter holds one copy in one place.
REASONING_EFFORT_MEMBER: Final[str] = "reasoning_effort"

#: The one effort `probe` measures and the only value an opt-in request carries today.
LOW_REASONING_EFFORT: Final[str] = "low"

#: The closed reasoning vocabulary the published profile defines: `default` omits the member and
#: `low` sends it. A request member outside this tuple is refused before a request is built.
REASONING_EFFORTS: Final[tuple[str, ...]] = ("default", LOW_REASONING_EFFORT)


class RepairCategory(StrEnum):
    """Closed classification of one response that failed the documented validation path.

    The category selects the one repair instruction and is the only description of a refused
    response that reaches a log record, so a later receipt can count failures by category without
    reading content. It is derived from Pydantic's closed error `type` values and the field names
    its `loc` path names in the caller's own schema, never from the error's `input`, `ctx`, message
    text or a provider value, which is why the vocabulary is closed rather than free-form.

    Attributes:
        MALFORMED_JSON: The reply did not decode as JSON at all.
        MISSING_FIELD: A required field the caller's schema declares was absent.
        SPAN_BOUNDS: A span's offsets were negative or inverted, or its excerpt disagreed with the
            width the offsets name.
        BASIS_PRIORITY: A requirement's basis disagreed with its priority, its priority with the
            wording it quotes, or an inferred item was not left uncertain with a labelled basis.
        SKILL_IDENTIFIER: A `skill`-shaped value did not match the canonical identifier pattern.
        GENERIC_SCHEMA: Valid JSON that failed a field or validator this adapter does not classify.
    """

    MALFORMED_JSON = "malformed_json"
    MISSING_FIELD = "missing_field"
    SPAN_BOUNDS = "span_bounds"
    BASIS_PRIORITY = "basis_priority"
    SKILL_IDENTIFIER = "skill_identifier"
    GENERIC_SCHEMA = "generic_schema"


#: Placeholder the missing-field instruction replaces with the omitted allowlisted field names.
_MISSING_FIELD_PLACEHOLDER: Final[str] = "{fields}"

#: The fixed, engine-authored repair instruction for each closed category.
#:
#: Every entry is code-owned, so it can never quote untrusted text and changes neither the versioned
#: prompt asset nor the caller's pinned prompt version. The one value ever interpolated is a field
#: name the caller's own schema declares, which `_missing_field_names` proves before it is used; the
#: invalid response, an excerpt, a provider message, a learnt identifier and every validator `ctx`
#: value stay out. Each instruction repeats the output rule the prompt asset already states: exactly
#: one JSON object and nothing else.
REPAIR_INSTRUCTIONS: Final[Mapping[RepairCategory, str]] = MappingProxyType(
    {
        RepairCategory.MALFORMED_JSON: (
            "Your previous reply was not valid JSON. Reply with exactly one JSON object that "
            "satisfies the schema in the system prompt, with no prose and no code fences."
        ),
        RepairCategory.MISSING_FIELD: (
            "Your previous reply omitted the required field(s) {fields}. Reply with exactly one "
            "JSON object that includes every required field of the schema in the system prompt, "
            "with no prose and no code fences."
        ),
        RepairCategory.SPAN_BOUNDS: (
            "One or more source spans are invalid. `start` must be the zero-based code-point index "
            "of the first quoted character, `end` the exclusive end, and `excerpt` exactly "
            "`source[start:end]` with `start < end`. Reply with exactly one corrected JSON object, "
            "with no prose and no code fences."
        ),
        RepairCategory.BASIS_PRIORITY: (
            "A requirement's basis and priority disagree with the evidence it quotes. An explicit "
            "item must quote its evidence and its priority must match the quoted wording; an "
            "inferred item quotes nothing, stays uncertain and carries a labelled basis. Reply "
            "with exactly one corrected JSON object, with no prose and no code fences."
        ),
        RepairCategory.SKILL_IDENTIFIER: (
            "A `skill` or concept value is not a canonical identifier. Use one exact canonical "
            "`skill:<slug>` or `concept:<slug>` identifier from the reviewed catalogue the system "
            "prompt lists. Reply with exactly one corrected JSON object, with no prose and no "
            "code fences."
        ),
        RepairCategory.GENERIC_SCHEMA: (
            "Your previous reply was valid JSON but did not satisfy the output schema. Satisfy "
            "every field and validator in the schema in the system prompt. Reply with exactly one "
            "JSON object, with no prose and no code fences."
        ),
    }
)


class LiveFailureKind(StrEnum):
    """Closed reason code a redacted live-provider failure carries (D-19; D-06).

    The vocabulary is closed because the value reaches a log record and, through
    `LiveProviderError.kind`, a developer report. None of these values can carry provider text, a
    prompt, a response body or a credential, which is exactly why a free-form provider message is
    never used instead.

    Attributes:
        TIMEOUT: A request exceeded the configured timeout after it may have reached the provider.
        CONNECTION: The connection failed before a response existed.
        AUTHENTICATION: The provider refused the configured credential.
        RATE_LIMITED: The provider answered 429; safe to retry after a budget check.
        REQUEST_REJECTED: The provider refused the request shape or the model identifier.
        SERVER_ERROR: The provider answered a 5xx or otherwise failed at its side.
        MALFORMED_RESPONSE: A 2xx body was not a Chat Completions object this adapter can parse.
        UNPROBED: A live call was attempted before the capability probe ran.
        PROBE_MISMATCH: The probe measured a compatibility fact that makes live work impossible.
        MODEL_MISMATCH: The provider answered for a different model than the configured one.
    """

    TIMEOUT = "timeout"
    CONNECTION = "connection"
    AUTHENTICATION = "authentication"
    RATE_LIMITED = "rate_limited"
    REQUEST_REJECTED = "request_rejected"
    SERVER_ERROR = "server_error"
    MALFORMED_RESPONSE = "malformed_response"
    UNPROBED = "unprobed"
    PROBE_MISMATCH = "probe_mismatch"
    MODEL_MISMATCH = "model_mismatch"


class LiveProviderError(ProviderFailure):
    """A typed, redacted live-provider failure: a closed code, a kind and an HTTP status.

    It is a D-06 `ProviderFailure`, so the runtime catches the family and translates the code into
    an operation failure without inspecting provider text. `message` is built only from the closed
    kind, a status and engine-chosen identifiers; the provider's own error body, request headers,
    prompt and response text are never attached. `retryable` says whether the caller may retry the
    same request unchanged, and the adapter clears it once its own single retry is exhausted so the
    runtime cannot silently multiply spend.

    Attributes:
        kind: Closed reason code describing the failure.
        status: HTTP status of the failed response, or `None` when no response existed.
        malformed_shape: Structural summary of a 2xx body the completion parser refused, or `None`
            when the failure is not a malformed completion. It holds key names, type names and
            counts only, so a diagnostic can say what the body looked like without carrying a
            provider message, a prompt or model output.
    """

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        kind: LiveFailureKind,
        status: int | None = None,
        retryable: bool = False,
        details: ErrorDetails | None = None,
        malformed_shape: MalformedCompletionShape | None = None,
    ) -> None:
        """Build one redacted provider failure.

        Args:
            code: Closed D-06 code the runtime translates into an operation failure.
            message: Safe summary built from the kind, a status and identifiers only.
            kind: Closed reason code this failure records.
            status: HTTP status of the failed response, or `None` when no response existed.
            retryable: Whether a caller may retry the same request unchanged.
            details: Optional D-06 allowlisted facts; no adapter call site supplies provider text.
            malformed_shape: Text-free structure of a refused 2xx body, for a diagnostic log line.
        """
        super().__init__(code, message, details=details, retryable=retryable)
        self.kind = kind
        self.status = status
        self.malformed_shape = malformed_shape


@dataclass(frozen=True, slots=True)
class ProviderUsage:
    """Token and cost figures one Chat Completions response reported.

    The port's `Usage` record has no cached-token field, while the spend ledger does (plan §7.2), so
    the adapter keeps the provider's exact figures here and renders the port record for the engine.
    A figure the provider did not report is `None`, never zero (T30). Cost is whatever the provider
    itself reported; Deploy reports tokens rather than a price, so LIVE.02 prices those tokens and
    the §7.2 ledger stores the estimate in integer micro-USD.

    Attributes:
        input_tokens: Prompt tokens the provider reported, or `None` when it reported none.
        output_tokens: Completion tokens the provider reported, or `None` when it reported none.
        cached_input_tokens: Cached prompt tokens, or `None` when unreported.
        cost: Provider-reported cost as a non-negative decimal, or `None` when unreported.
    """

    input_tokens: int | None
    output_tokens: int | None
    cached_input_tokens: int | None
    cost: Decimal | None

    @classmethod
    def unreported(cls) -> ProviderUsage:
        """Return the record for a response that carried no usage at all.

        Returns:
            A record whose every figure is `None`, so a caller can never read the absence as zero.
        """
        return cls(
            input_tokens=None,
            output_tokens=None,
            cached_input_tokens=None,
            cost=None,
        )

    def to_contract_usage(self) -> Usage:
        """Render the figures as the engine's `Usage` record.

        Returns:
            The measured figures with `unknown=True` when any figure is missing, matching the port's
            one definition of unknown (T30).
        """
        return Usage(
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            cost=self.cost,
            unknown=self.input_tokens is None or self.output_tokens is None or self.cost is None,
        )


@dataclass(frozen=True, slots=True)
class _Completion:
    """One parsed Chat Completions response.

    Attributes:
        content: The assistant message text. Untrusted model output: parsed and validated, never
            logged or attached to an error.
        reported_model: Model identifier the provider named, or `None` when it named none.
        usage: Usage the response reported, or an unreported record.
    """

    content: str
    reported_model: str | None
    usage: ProviderUsage


#: Grammar a provider-controlled key name must match before a diagnostic may print it.
#:
#: Envelope keys are short tokens, so a long or punctuated key is not something a Chat Completions
#: object should carry. Printing only token-shaped keys keeps a diagnostic from becoming a channel
#: for provider text, while still naming the fields a reviewer needs to diagnose a shape mismatch.
SAFE_KEY_PATTERN: Final[str] = r"[A-Za-z_][A-Za-z0-9_-]{0,23}"

#: How many safe key names one shape summary prints per level.
MAX_SHAPE_KEYS: Final[int] = 12

#: Closed vocabulary of a Chat Completions `finish_reason`, mapped from provider text.
FINISH_REASONS: Final[frozenset[str]] = frozenset(
    {"stop", "length", "tool_calls", "content_filter", "function_call"}
)


@dataclass(frozen=True, slots=True)
class MalformedCompletionShape:
    """Text-free structure of one 2xx body the Chat Completions parser refused.

    A malformed 2xx body used to be reported only as a kind and a status, which cannot say whether
    the provider answered with a legitimate variant the adapter should accept or with an empty
    completion. This record names the envelope's shape instead: safe key names, Python type names
    and counts. It never carries message content, an excerpt, a provider message or a header, so a
    diagnostic may print it and a test can prove the redaction.

    Attributes:
        body_bytes: Size of the response body in bytes.
        body_is_json: Whether the body parsed as a JSON object at all.
        top_level_keys: Sorted safe key names of the top-level object, capped at `MAX_SHAPE_KEYS`.
        top_level_key_count: Distinct key count at the top level, including names not printed.
        choices_length: Length of `choices` when it is a list, otherwise `0`.
        choice_keys: Sorted safe key names of `choices[0]` when it is an object.
        choice_key_count: Distinct key count of `choices[0]`, including names not printed.
        message_keys: Sorted safe key names of `choices[0].message` when it is an object.
        message_key_count: Distinct key count of that message, including names not printed.
        content_python_type: `type(content).__name__`, or `"absent"` when the message has none.
        content_types: Sorted element type names when `content` is a list, otherwise empty.
        content_length: Code-point length when `content` is a string, otherwise `None`.
        content_part_count: Element count when `content` is a list, otherwise `None`.
        content_item_keys: Sorted safe key names across object elements of a list content.
        content_item_key_count: Distinct element key count, including names not printed.
        finish_reason: The closed `finish_reason` value, `"other"` for an unrecognised string or
            `None` when the field is absent.
    """

    body_bytes: int
    body_is_json: bool
    top_level_keys: tuple[str, ...]
    top_level_key_count: int
    choices_length: int
    choice_keys: tuple[str, ...]
    choice_key_count: int
    message_keys: tuple[str, ...]
    message_key_count: int
    content_python_type: str
    content_types: tuple[str, ...]
    content_length: int | None
    content_part_count: int | None
    content_item_keys: tuple[str, ...]
    content_item_key_count: int
    finish_reason: str | None


@dataclass(frozen=True, slots=True)
class _StreamProbe:
    """Result of the streaming capability probe.

    Attributes:
        supported: True when at least one stream data event arrived.
        reports_usage: True when a stream chunk carried usage figures.
        usage: Usage from the last stream chunk that reported one, or `None`.
    """

    supported: bool
    reports_usage: bool
    usage: ProviderUsage | None


@dataclass(frozen=True, slots=True)
class _Exchange:
    """One low-level HTTP exchange, before the caller interprets its body.

    Attributes:
        response: The HTTP response, or `None` when no response existed.
        failure: The typed failure for a non-2xx response, or `None`.
        may_be_billed: True when the attempt may already have cost money, so a retry needs a fresh
            budget check even though no completion was accepted.
        feature_rejected: True for a 400 or 422, the statuses a compatibility probe may read as an
            unsupported optional request field.
    """

    response: httpx.Response | None
    failure: LiveProviderError | None
    may_be_billed: bool
    feature_rejected: bool


#: A ledger check invoked before every provider attempt, including a retry.
#:
#: LIVE.02 supplies a check that raises `BUDGET_EXCEEDED` when the remaining budget cannot cover the
#: next call. Its presence is also what permits a retry after an attempt that may already have been
#: billed; without it the adapter refuses that retry rather than risking an unchecked second charge.
type BudgetCheck = Callable[[], None]

#: A listener told the exact usage of every provider completion, cache figures included.
#:
#: LIVE.02 uses it to write one `spend_ledger` row per call. It is called after a response is parsed
#: and before validation or repair, so a completion that fails validation is still recorded.
type UsageListener = Callable[[ProviderUsage], None]


def _mapping(value: object) -> Mapping[str, object] | None:
    """Narrow one parsed JSON value to a string-keyed mapping.

    Args:
        value: Any value from `json.loads`.

    Returns:
        The value as a `Mapping[str, object]` when it is a JSON object, otherwise `None`.
    """
    if not isinstance(value, dict):
        return None
    return cast("dict[str, object]", value)


def _non_negative_int(value: object) -> int | None:
    """Read one non-negative integer figure from parsed JSON.

    Args:
        value: Candidate token count.

    Returns:
        The integer, or `None` when the value is absent, a boolean, a float, a string or negative.
        A boolean is rejected because `bool` is an `int` subclass and cannot be a token count.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _decimal_cost(value: object) -> Decimal | None:
    """Read one non-negative, finite provider-reported cost.

    Args:
        value: Candidate cost from the provider's usage object.

    Returns:
        The exact decimal, or `None` when the value is not a number or a numeric string, is
        negative, or is not finite. A float is converted through its text form so the decimal is
        never widened by binary floating-point arithmetic.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation, ValueError:
        return None
    if not amount.is_finite() or amount < 0:
        return None
    return amount


def _reported_usage(document: Mapping[str, object]) -> ProviderUsage | None:
    """Extract the usage record a Chat Completions body reported, if any.

    Args:
        document: Parsed provider response.

    Returns:
        The provider's figures, or `None` when the body carried no usage object.
    """
    usage = _mapping(document.get("usage"))
    if usage is None:
        return None
    cached_input_tokens: int | None = None
    details = _mapping(usage.get("prompt_tokens_details"))
    if details is not None:
        cached_input_tokens = _non_negative_int(details.get("cached_tokens"))
    return ProviderUsage(
        input_tokens=_non_negative_int(usage.get("prompt_tokens")),
        output_tokens=_non_negative_int(usage.get("completion_tokens")),
        cached_input_tokens=cached_input_tokens,
        cost=_decimal_cost(usage.get("cost")),
    )


def _summed(figures: Sequence[int | None]) -> int | None:
    """Sum one token figure across calls without inventing an unreported value.

    Args:
        figures: The same figure from every call, in call order.

    Returns:
        The total when every call reported the figure, otherwise `None`; a partial total would
        understate usage, so it is reported as unknown instead (T30).
    """
    if any(figure is None for figure in figures):
        return None
    return sum(figure for figure in figures if figure is not None)


def _summed_cost(figures: Sequence[Decimal | None]) -> Decimal | None:
    """Sum the provider-reported cost across calls without inventing one.

    Args:
        figures: Cost from every call, in call order.

    Returns:
        The exact total when every call reported a cost, otherwise `None`.
    """
    if any(figure is None for figure in figures):
        return None
    return sum((figure for figure in figures if figure is not None), Decimal(0))


def _aggregate_usage(reported: Sequence[ProviderUsage]) -> Usage:
    """Combine the usage of every call one generation made into one operation-level record.

    Args:
        reported: One record per call, in call order, including a completion that failed
            validation before the permitted repair.

    Returns:
        The record with each fully reported figure summed and the rest left `None` with
        `unknown=True`.
    """
    if not reported:
        return Usage(unknown=True)
    input_tokens = _summed([usage.input_tokens for usage in reported])
    output_tokens = _summed([usage.output_tokens for usage in reported])
    cost = _summed_cost([usage.cost for usage in reported])
    return Usage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost=cost,
        unknown=input_tokens is None or output_tokens is None or cost is None,
    )


def _json_document(text: str) -> Mapping[str, object] | None:
    """Parse one response body as a JSON object, tolerating a fence or surrounding prose.

    A live model answers with one JSON object and may still wrap it in a ```json fence or put a
    sentence in front of it. Parsing the whole body turns that into an invalid-output refusal, and a
    refusal costs the attempt its only repair, so the object is located first and nothing inside it
    is cleaned: a malformed member still fails to decode.

    Args:
        text: Response body text. Untrusted provider output.

    Returns:
        The parsed mapping, or `None` when the body holds no JSON object.
    """
    try:
        payload: object = json.loads(_unfenced(text))
    except ValueError:
        return None
    return _mapping(payload)


def _unfenced(text: str) -> str:
    """Return the text of one response with its code fence or surrounding prose removed.

    Args:
        text: Response body or assistant message text. Untrusted provider output.

    Returns:
        The body unchanged when it is already one bare object, the fenced block's contents when the
        body opens with a fence, or the slice from the first `{` to the last `}` when prose surrounds
        the object. A body with no `{` is returned unchanged, so the caller's decode still fails and
        the refusal is unchanged rather than invented.
    """
    stripped = text.strip()
    if stripped.startswith("```"):
        first_break = stripped.find("\n")
        if first_break >= 0:
            closing = stripped.rfind("```")
            if closing > first_break:
                return stripped[first_break + 1 : closing].strip()
    opening = stripped.find("{")
    closing_brace = stripped.rfind("}")
    if opening < 0 or closing_brace < opening:
        return stripped
    return stripped[opening : closing_brace + 1]


def _parse_completion(response: httpx.Response) -> _Completion | None:
    """Parse one 2xx response as a Chat Completions object, streamed or buffered.

    Every live call outside the tutor streams its answer, because a non-streamed completion sends
    nothing for the whole generation and the provider's CDN edge closes a response that produces no
    bytes within 60 s. A provider may still ignore `stream` and answer with one JSON object, so both
    shapes are accepted here and no caller has to know which one it got.

    Args:
        response: Provider response already known to have a 2xx status.

    Returns:
        The content, reported model and usage, or `None` when the body is too large, not JSON, or
        does not hold a non-empty assistant message. An event stream counts as one of those shapes
        only through its deltas: a stream that accumulated no text falls through to the JSON
        branch, which a stream body cannot satisfy, so the caller still sees a malformed response.
    """
    if len(response.content) > MAX_RESPONSE_BYTES:
        return None
    streamed = _parse_stream_completion(response.text)
    if streamed is not None:
        return streamed
    document = _json_document(response.text)
    if document is None:
        return None
    choices = document.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    # The list came from parsed JSON, so each item is narrowed at the boundary below.
    first = _mapping(cast("list[object]", choices)[0])
    if first is None:
        return None
    message = _mapping(first.get("message"))
    if message is None:
        return None
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        return None
    reported_model = document.get("model")
    return _Completion(
        content=content,
        reported_model=reported_model if isinstance(reported_model, str) else None,
        usage=_reported_usage(document) or ProviderUsage.unreported(),
    )


def _stream_documents(text: str) -> Iterator[Mapping[str, object]]:
    """Read one Server-Sent Events body as the JSON payloads of its `data:` lines.

    Args:
        text: Response body text. Untrusted provider output.

    Returns:
        One parsed object per decodable `data:` line, in arrival order, stopping at `[DONE]`. A line
        that is not JSON, or that decodes to something other than an object, is skipped rather than
        refused: one corrupt chunk must not discard the deltas around it.
    """
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("data:"):
            continue
        data = stripped[len("data:") :].strip()
        if data == "[DONE]":
            return
        if not data:
            continue
        try:
            payload: object = json.loads(data)
        except ValueError:
            continue
        document = _mapping(payload)
        if document is not None:
            yield document


def _parse_stream_completion(text: str) -> _Completion | None:
    """Assemble one streamed Chat Completions answer from its delta chunks.

    Args:
        text: Response body text, either an event stream or a buffered JSON completion.

    Returns:
        The concatenated delta text with the last reported usage and any named model, or `None` when
        no chunk carried delta text. A buffered JSON body carries no `data:` line, so it takes this
        path to a `None` and the caller parses it as JSON instead. Only the final chunk of a stream
        reports usage (`stream_options.include_usage`), so the last one seen wins and an absent one
        stays unreported rather than becoming a zero cost.
    """
    parts: list[str] = []
    reported_model: str | None = None
    usage: ProviderUsage | None = None
    for document in _stream_documents(text):
        model = document.get("model")
        if isinstance(model, str):
            reported_model = model
        reported = _reported_usage(document)
        if reported is not None:
            usage = reported
        parts.append(_delta_text(document))
    content = "".join(parts)
    if not content.strip():
        return None
    return _Completion(
        content=content,
        reported_model=reported_model,
        usage=usage or ProviderUsage.unreported(),
    )


def _delta_text(document: Mapping[str, object]) -> str:
    """Read the one assistant delta a stream chunk carries, if any.

    Args:
        document: One parsed chunk of an event stream.

    Returns:
        The `choices[0].delta.content` string, or the empty string when this chunk carries none: a
        role-only chunk, a final usage chunk and anything unexpected all contribute no text.
    """
    choices = document.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = _mapping(cast("list[object]", choices)[0])
    if first is None:
        return ""
    delta = _mapping(first.get("delta"))
    if delta is None:
        return ""
    content = delta.get("content")
    return content if isinstance(content, str) else ""


def _safe_key_names(value: Mapping[str, object]) -> tuple[tuple[str, ...], int]:
    """Return the printable key names of one JSON object and its full distinct key count.

    Args:
        value: Parsed JSON object from an untrusted provider body.

    Returns:
        The sorted key names that match `SAFE_KEY_PATTERN`, capped at `MAX_SHAPE_KEYS`, and the
        number of distinct keys the object actually holds. A key that is not a short token is
        counted but never printed, so provider-supplied text cannot ride a diagnostic line.
    """
    safe = sorted(key for key in value if re.fullmatch(SAFE_KEY_PATTERN, key) is not None)
    return tuple(safe[:MAX_SHAPE_KEYS]), len(value)


def _content_shape(
    message: Mapping[str, object] | None,
) -> tuple[str, tuple[str, ...], int | None, int | None]:
    """Summarise one assistant message's `content` without reading any of its text.

    Args:
        message: The parsed `choices[0].message` object, or `None` when it is absent.

    Returns:
        The value's Python type name (or `"absent"`), the sorted element type names when the value
        is a list, the code-point length when it is a string, and the element count when it is a
        list. Nothing here returns the value itself.
    """
    if message is None or "content" not in message:
        return "absent", (), None, None
    value = message["content"]
    type_name = type(value).__name__
    if isinstance(value, str):
        return type_name, (), len(value), None
    if isinstance(value, list):
        elements = cast("list[object]", value)
        types = tuple(sorted({type(item).__name__ for item in elements}))
        return type_name, types, None, len(elements)
    return type_name, (), None, None


def _completion_shape(response: httpx.Response) -> MalformedCompletionShape:
    """Summarise the structure of one 2xx body the completion parser refused.

    Args:
        response: Provider response already known to have a 2xx status.

    Returns:
        The text-free shape a diagnostic may log. The body is re-read here, after the parser already
        refused it, so this function repeats no acceptance rule and can never turn a refusal into a
        success.
    """
    body_bytes = len(response.content)
    document = _json_document(response.text)
    if document is None:
        return MalformedCompletionShape(
            body_bytes=body_bytes,
            body_is_json=False,
            top_level_keys=(),
            top_level_key_count=0,
            choices_length=0,
            choice_keys=(),
            choice_key_count=0,
            message_keys=(),
            message_key_count=0,
            content_python_type="absent",
            content_types=(),
            content_length=None,
            content_part_count=None,
            content_item_keys=(),
            content_item_key_count=0,
            finish_reason=None,
        )
    top_level_keys, top_level_key_count = _safe_key_names(document)
    choices = document.get("choices")
    choice_list: list[object] = cast("list[object]", choices) if isinstance(choices, list) else []
    choice = _mapping(choice_list[0]) if choice_list else None
    choice_keys, choice_key_count = _safe_key_names(choice) if choice is not None else ((), 0)
    message = _mapping(choice.get("message")) if choice is not None else None
    message_keys, message_key_count = _safe_key_names(message) if message is not None else ((), 0)
    content = None if message is None else message.get("content")
    content_python_type, content_types, content_length, content_part_count = _content_shape(message)
    item_keys: set[str] = set()
    item_key_count = 0
    if isinstance(content, list):
        for element in cast("list[object]", content):
            item = _mapping(element)
            if item is None:
                continue
            keys, count = _safe_key_names(item)
            item_keys.update(keys)
            item_key_count += count
    finish_reason_value = choice.get("finish_reason") if choice is not None else None
    finish_reason = (
        finish_reason_value
        if isinstance(finish_reason_value, str) and finish_reason_value in FINISH_REASONS
        else ("other" if isinstance(finish_reason_value, str) else None)
    )
    return MalformedCompletionShape(
        body_bytes=body_bytes,
        body_is_json=True,
        top_level_keys=top_level_keys,
        top_level_key_count=top_level_key_count,
        choices_length=len(choice_list),
        choice_keys=choice_keys,
        choice_key_count=choice_key_count,
        message_keys=message_keys,
        message_key_count=message_key_count,
        content_python_type=content_python_type,
        content_types=content_types,
        content_length=content_length,
        content_part_count=content_part_count,
        content_item_keys=tuple(sorted(item_keys)[:MAX_SHAPE_KEYS]),
        content_item_key_count=item_key_count,
        finish_reason=finish_reason,
    )


def _parse_stream_probe(response: httpx.Response) -> _StreamProbe | None:
    """Read one probed streamed response as Server-Sent Events.

    Args:
        response: Provider response already known to have a 2xx status.

    Returns:
        The streaming measurement, or `None` when the body is not usable as a stream at all. A
        normal JSON body is a measurement of "no stream event", not a parse failure, because a
        provider may ignore `stream` and answer with one completion instead.
    """
    if len(response.content) > MAX_RESPONSE_BYTES:
        return None
    saw_data = False
    reported_usage: ProviderUsage | None = None
    for line in response.text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("data:"):
            continue
        data = stripped[len("data:") :].strip()
        if data == "[DONE]":
            break
        try:
            payload: object = json.loads(data)
        except ValueError:
            continue
        document = _mapping(payload)
        if document is None:
            continue
        choices = document.get("choices")
        if isinstance(choices, list):
            saw_data = True
        usage = _reported_usage(document)
        if usage is not None:
            reported_usage = usage
    if not saw_data:
        return _StreamProbe(supported=False, reports_usage=False, usage=None)
    return _StreamProbe(
        supported=True,
        reports_usage=reported_usage is not None,
        usage=reported_usage,
    )


#: `skill`-shaped schema field names whose pattern names a canonical catalogue identifier.
_IDENTIFIER_FIELDS: Final[frozenset[str]] = frozenset(
    {"skill", "from_skill", "to_skill", "concept"}
)

#: The three fields a span or quote record declares; a model declaring all three is one.
_SPAN_FIELDS: Final[frozenset[str]] = frozenset({"start", "end", "excerpt"})

#: Pydantic error types that make one span field itself the failing value.
#:
#: Only the field-level codes a span bound or an excerpt width can produce are listed; a model-level
#: `value_error` is classified from the model the error location points at instead.
_SPAN_ERROR_TYPES: Final[frozenset[str]] = frozenset(
    {
        "greater_than",
        "greater_than_equal",
        "less_than",
        "less_than_equal",
        "int_type",
        "int_parsing",
        "string_too_short",
    }
)


@dataclass(frozen=True, slots=True)
class _InvalidOutput:
    """One response the validation path refused, with its closed repair classification.

    Attributes:
        kind: The port's closed `FailureKind`; `json_syntax` for text that did not decode and
            `schema` for JSON a validator refused.
        category: Closed repair category that selects the one repair instruction and is logged.
        missing_fields: Sorted, allowlisted schema field names the response omitted. Empty unless
            the category is `MISSING_FIELD`.
    """

    kind: FailureKind
    category: RepairCategory
    missing_fields: tuple[str, ...] = ()


def _strip_annotation(annotation: object) -> object | None:
    """Unwrap `Annotated` and a one-member optional until a concrete type remains.

    Args:
        annotation: Type annotation read from a `StrictModel` field.

    Returns:
        The concrete type, `NoneType` included, or `None` when the annotation is a union of more
        than one non-null member, which this classifier does not resolve.
    """
    while True:
        origin = get_origin(annotation)
        if origin is Annotated:
            annotation = get_args(annotation)[0]
            continue
        if origin is UnionType or origin is Union:
            members = [item for item in get_args(annotation) if item is not type(None)]
            if len(members) != 1:
                return None
            annotation = members[0]
            continue
        return annotation


def _sequence_item(annotation: object, index: int) -> object | None:
    """Return the item annotation of a sequence field at one position.

    Args:
        annotation: Resolved annotation such as `tuple[Span, ...]` or `tuple[str, int]`.
        index: Position the Pydantic error location names.

    Returns:
        The item annotation, or `None` when the annotation is not a sequence this adapter reads.
    """
    args: tuple[object, ...] = get_args(annotation)
    items: tuple[object, ...] = tuple(argument for argument in args if argument is not Ellipsis)
    if not items:
        return None
    if args[-1] is Ellipsis:
        return items[0]
    return items[index] if index < len(items) else items[-1]


def _field_annotation(annotation: object, field: str) -> object | None:
    """Return one declared model field's annotation.

    Args:
        annotation: Resolved annotation expected to be a strict model subclass.
        field: Field name taken from a Pydantic error location.

    Returns:
        The field's annotation, or `None` when the annotation is not a model that declares it. Only
        schema-declared names are followed, so a name the model invented resolves to nothing.
    """
    if not (isinstance(annotation, type) and issubclass(annotation, BaseModel)):
        return None
    declared = annotation.model_fields.get(field)
    return None if declared is None else declared.annotation


def _annotation_at(output_schema: type[StrictModel], loc: Sequence[str | int]) -> object | None:
    """Resolve the annotation one Pydantic error location path names in a schema.

    Args:
        output_schema: Strict proposal model the response had to satisfy.
        loc: Pydantic `loc` path of one reported error.

    Returns:
        The declared annotation at that path, unwrapped, or `None` when the path names nothing the
        caller's schema declares.
    """
    annotation: object = output_schema
    for step in loc:
        resolved = _strip_annotation(annotation)
        if resolved is None:
            return None
        annotation = (
            _sequence_item(resolved, step)
            if isinstance(step, int)
            else _field_annotation(resolved, step)
        )
        if annotation is None:
            return None
    return _strip_annotation(annotation)


def _model_at(output_schema: type[StrictModel], loc: Sequence[str | int]) -> type[BaseModel] | None:
    """Return the model one error location points at, when it points at a model.

    Args:
        output_schema: Strict proposal model the response had to satisfy.
        loc: Pydantic `loc` path; a field error's parent model is `loc[:-1]`.

    Returns:
        The declared model, or `None` when the path names a scalar or cannot be resolved.
    """
    annotation = _annotation_at(output_schema, loc)
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    return None


def _last_field(loc: Sequence[str | int]) -> str | None:
    """Return the final field name of one error location, ignoring a sequence index.

    Args:
        loc: Pydantic `loc` path.

    Returns:
        The last element when it is a field name, otherwise `None`.
    """
    if loc and isinstance(loc[-1], str):
        return loc[-1]
    return None


def _category_of(
    output_schema: type[StrictModel], error_type: str, loc: Sequence[str | int]
) -> RepairCategory:
    """Classify one Pydantic error from its closed type and its schema-declared field path.

    Only the error `type`, its `loc` and the caller's own schema are read. The error's `input`,
    `ctx`, message and URL are never inspected, because they can carry model or provider text.

    Args:
        output_schema: Strict proposal model the response had to satisfy.
        error_type: Pydantic's closed error type, for example `missing` or `value_error`.
        loc: Pydantic's location path for the error.

    Returns:
        The most specific category this error supports, otherwise `GENERIC_SCHEMA`.
    """
    if error_type == "missing":
        return RepairCategory.MISSING_FIELD
    field = _last_field(loc)
    if error_type == "string_pattern_mismatch" and field in _IDENTIFIER_FIELDS:
        return RepairCategory.SKILL_IDENTIFIER
    failing = _model_at(output_schema, loc)
    if failing is not None and error_type == "value_error":
        declared = frozenset(failing.model_fields)
        if _SPAN_FIELDS <= declared:
            return RepairCategory.SPAN_BOUNDS
        if "basis" in declared and "priority" in declared:
            return RepairCategory.BASIS_PRIORITY
    if field in _SPAN_FIELDS and error_type in _SPAN_ERROR_TYPES:
        parent = _model_at(output_schema, loc[:-1])
        if parent is not None and _SPAN_FIELDS <= frozenset(parent.model_fields):
            return RepairCategory.SPAN_BOUNDS
    return RepairCategory.GENERIC_SCHEMA


def _missing_field_names(
    output_schema: type[StrictModel], errors: Sequence[tuple[str, Sequence[str | int]]]
) -> tuple[str, ...]:
    """Collect the required schema fields one refused response omitted.

    Args:
        output_schema: Strict proposal model the response had to satisfy.
        errors: Closed type and location of every reported error.

    Returns:
        Sorted, de-duplicated field names, each proved to be a field its parent model declares, so
        the repair instruction can name it without quoting anything the model wrote.
    """
    names: set[str] = set()
    for error_type, loc in errors:
        if error_type != "missing" or not loc:
            continue
        field = loc[-1]
        parent = _model_at(output_schema, loc[:-1])
        if isinstance(field, str) and parent is not None and field in parent.model_fields:
            names.add(field)
    return tuple(sorted(names))


def _classify_validation_failure(
    output_schema: type[StrictModel], error: ValidationError
) -> _InvalidOutput:
    """Reduce one Pydantic `ValidationError` to the closed repair classification.

    Args:
        output_schema: Strict proposal model the response had to satisfy.
        error: The validation failure. Its messages, inputs and contexts are never read.

    Returns:
        The invalid-output record carrying the category of the first error that classifies more
        specifically than `GENERIC_SCHEMA`, in the order Pydantic reported the errors, so a
        response with several failures is repaired against one deterministic instruction.
    """
    errors: list[tuple[str, Sequence[str | int]]] = [
        (item["type"], item["loc"]) for item in error.errors()
    ]
    category = RepairCategory.GENERIC_SCHEMA
    for error_type, loc in errors:
        candidate = _category_of(output_schema, error_type, loc)
        if candidate is not RepairCategory.GENERIC_SCHEMA:
            category = candidate
            break
    missing = _missing_field_names(output_schema, errors)
    if category is RepairCategory.MISSING_FIELD and not missing:
        # A `missing` error whose parent could not be resolved names no allowlisted field, so the
        # instruction would have nothing safe to say.
        category = RepairCategory.GENERIC_SCHEMA
    return _InvalidOutput(
        kind="schema",
        category=category,
        missing_fields=missing if category is RepairCategory.MISSING_FIELD else (),
    )


def _repair_instruction(outcome: _InvalidOutput) -> str:
    """Render the engine-authored repair instruction for one classified failure.

    Args:
        outcome: Classified refusal. Its category selects the template and only its allowlisted
            missing field names are ever interpolated.

    Returns:
        Instruction text that names a rule or a schema field and nothing the model wrote.
    """
    template = REPAIR_INSTRUCTIONS[outcome.category]
    if not outcome.missing_fields:
        return template
    names = ", ".join(f"`{name}`" for name in outcome.missing_fields)
    return template.replace(_MISSING_FIELD_PLACEHOLDER, names)


def _validate[ProposalT: StrictModel](
    output_schema: type[ProposalT], response_text: str
) -> ProposalT | _InvalidOutput:
    """Run one response text through the documented JSON and strict-schema path.

    The path is parse JSON then validate the strict output model. A refusal is reduced to a closed
    repair category: the text is untrusted (T09), so nothing derived from it — an error message, an
    input value, a validator context — may reach a caller. Semantic and span validation belong to
    the engine runtime, which owns the source snapshots and the citation rules, so this adapter
    adds no business rule of its own; its proposal models' own validators are classified above.

    Args:
        output_schema: Strict proposal model the response must satisfy.
        response_text: Raw provider message content. Untrusted text.

    Returns:
        The validated proposal, or the classified refusal of the first step that failed. A fenced or
        prose-padded object is parsed rather than refused, because a fence is formatting the model
        added to an otherwise well-formed answer.
    """
    try:
        payload: object = json.loads(_unfenced(response_text))
    except ValueError:
        return _InvalidOutput(kind="json_syntax", category=RepairCategory.MALFORMED_JSON)
    try:
        return output_schema.model_validate(payload)
    except ValidationError as error:
        return _classify_validation_failure(output_schema, error)


def validate_completion_text[ProposalT: StrictModel](
    output_schema: type[ProposalT], response_text: str
) -> ProposalT | FailureKind:
    """Run one response text through the documented JSON and strict-schema path.

    This is the public name of the adapter's own validation for a caller that assembles a response
    itself, such as the INF-C03 streaming diagnostic, which must not reimplement the rule. It adds
    no validation of its own: `_validate` is the one implementation, and this name reports the
    port's closed `FailureKind` rather than the buffered path's repair category.

    Args:
        output_schema: Strict proposal model the response must satisfy.
        response_text: Raw provider message content. Untrusted text.

    Returns:
        The validated proposal, or the port failure kind of the first step that failed.
    """
    outcome = _validate(output_schema, response_text)
    if isinstance(outcome, _InvalidOutput):
        return outcome.kind
    return outcome


def reported_provider_usage(document: Mapping[str, object]) -> ProviderUsage | None:
    """Read the usage record one Chat Completions document reported, if it reported one.

    The public name of the adapter's own usage reader, for a caller that parses response bodies
    itself, such as the INF-C03 streaming diagnostic's terminal chunk. It adds no behaviour: the
    buffered path keeps reading usage through `_reported_usage`, so both transports extract the
    same figures, cached tokens and provider-reported cost included.

    Args:
        document: Parsed provider response or stream chunk.

    Returns:
        The provider's figures, or `None` when the document carried no usage object.
    """
    return _reported_usage(document)


def _require_strict_model_subclass(output_schema: object) -> None:
    """Reject an output schema that is not a `StrictModel` subclass at run time.

    Args:
        output_schema: Whatever the caller supplied as the proposal model.

    Raises:
        TypeError: If the value is not a class, or not a `StrictModel` subclass. This can only be a
            programming error in untyped or reflective code, because `generate` is typed for a
            `StrictModel` subclass.
    """
    if not isinstance(output_schema, type) or not issubclass(output_schema, StrictModel):
        raise TypeError("output_schema must be a StrictModel subclass")


def _delta_chunks(text: str) -> tuple[str, ...]:
    """Split one validated answer into the fixed-width provisional deltas a stream replays.

    Args:
        text: Answer text to split; empty yields no chunk.

    Returns:
        Consecutive chunks of `DELTA_CHARS` code points except possibly the last, so concatenating
        them always returns `text` exactly and no character is cut in half.
    """
    return tuple(text[start : start + DELTA_CHARS] for start in range(0, len(text), DELTA_CHARS))


def _failure_message(kind: LiveFailureKind, status: int | None) -> str:
    """Render one safe failure summary from closed values only.

    Args:
        kind: Closed reason code describing the failure.
        status: HTTP status of the failed response, or `None` when no response existed.

    Returns:
        A sentence naming the kind and, when it exists, the status. It never quotes the provider's
        error body, the request, the prompt or the response content.
    """
    match kind:
        case LiveFailureKind.TIMEOUT:
            return "the live provider timed out before completing the response"
        case LiveFailureKind.CONNECTION:
            return "the live provider connection failed"
        case LiveFailureKind.AUTHENTICATION:
            return f"the live provider refused the credential with status {status}"
        case LiveFailureKind.RATE_LIMITED:
            return f"the live provider rate-limited the request with status {status}"
        case LiveFailureKind.REQUEST_REJECTED:
            return f"the live provider rejected the request with status {status}"
        case LiveFailureKind.SERVER_ERROR:
            return f"the live provider failed with status {status}"
        case LiveFailureKind.MALFORMED_RESPONSE:
            return "the live provider returned a response that is not a Chat Completions object"
        case LiveFailureKind.UNPROBED:
            return (
                "the live provider capabilities were not probed; ADR-013 requires a capability "
                "probe before any live call"
            )
        case LiveFailureKind.PROBE_MISMATCH:
            return (
                "the capability probe found a compatibility mismatch that makes live work "
                "impossible; D-19 requires a finding and a stop rather than a silent fallback"
            )
        case LiveFailureKind.MODEL_MISMATCH:
            return (
                "the live provider answered for a different model than the configured one; D-19 "
                "treats a model mismatch as a finding and a stop"
            )


def _classify_status(status: int) -> tuple[LiveFailureKind, bool, bool]:
    """Classify one non-2xx HTTP status into a kind, retryability and billing risk.

    Args:
        status: HTTP status of the provider response.

    Returns:
        The closed kind, whether a retry is permitted and whether the attempt may already have been
        billed. A 429 or 503 is refused before processing, so it is retryable without a fresh
        budget check; a 5xx or 408 may have reached the model, so it is not.
    """
    if status in {401, 403}:
        return LiveFailureKind.AUTHENTICATION, False, False
    if status == 429:
        return LiveFailureKind.RATE_LIMITED, True, False
    if status == 408:
        return LiveFailureKind.TIMEOUT, True, True
    if status == 503:
        return LiveFailureKind.SERVER_ERROR, True, False
    if 500 <= status < 600:
        return LiveFailureKind.SERVER_ERROR, True, True
    return LiveFailureKind.REQUEST_REJECTED, False, False


def _is_json_object(text: str) -> bool:
    """Report whether a model answer is one JSON object.

    Args:
        text: Message content from a JSON-mode probe.

    Returns:
        True when the content parses as a JSON object, which is what JSON mode promised.
    """
    try:
        payload: object = json.loads(text)
    except ValueError:
        return False
    return isinstance(payload, dict)


def _closed_body_members(body_members: object) -> dict[str, object]:
    """Validate the one extra request-body member the live adapter will carry.

    The live adapter builds every generation request itself, so an extra member is a closed seam
    rather than a second request builder: only the provider's documented reasoning member, with a
    value from the published reasoning vocabulary, may travel through it. The member and its
    vocabulary are the adapter's own constants, because production code must not import the opt-in
    diagnostic module; `tests/adapters/test_live_gateway.py` proves they equal the published ones.
    The argument is typed as `object` because refusing a non-mapping is part of this function's
    contract.

    Args:
        body_members: Members the caller's reasoning profile adds, or `None` for a default request.

    Returns:
        A fresh mapping of validated members to merge into the buffered request body. It is empty
        when no member was supplied, so a default request carries no reasoning member.

    Raises:
        ValueError: If the value is not a mapping, names a member other than the documented
            reasoning member, or uses a value outside the published reasoning vocabulary. The
            message names the member and never a prompt, context or credential value.
    """
    if body_members is None:
        return {}
    if not isinstance(body_members, Mapping):
        raise ValueError(
            "body_members must be a mapping of documented request-body members; the live adapter "
            "refuses any other request shape"
        )
    mapping = cast("Mapping[str, object]", body_members)

    members: dict[str, object] = {}
    for member, value in mapping.items():
        if member != REASONING_EFFORT_MEMBER:
            raise ValueError(
                f"body_members may carry only the documented {REASONING_EFFORT_MEMBER!r} member; "
                f"{member!r} is not a member the live adapter sends"
            )
        if not isinstance(value, str) or value not in REASONING_EFFORTS:
            raise ValueError(
                f"the {REASONING_EFFORT_MEMBER!r} member must be one of "
                f"{', '.join(REASONING_EFFORTS)}; the request named a value outside the "
                "published reasoning vocabulary"
            )
        members[member] = value
    return members


@dataclass(frozen=True, slots=True)
class DiagnosticStreamAttempt:
    """One opened streaming response and the provenance its result would record.

    INF-C03's diagnostic transport needs the provider's own first answer delta, which a buffered
    response cannot show. This record is what `LiveGateway.open_diagnostic_stream` hands it: the
    unread response, so the reader owns the read timeout and the delta loop, plus the two
    identifiers a `ModelResult` needs. It exposes nothing else about the gateway, so a diagnostic
    cannot read the credential, the prompt tree or the endpoint's configuration from it.

    Attributes:
        response: The unread 2xx response. The caller must close it, and only a documented
            parsing path may turn its bytes into a value.
        prompt_version: Prompt version directory the request's prompt was read from.
        model_version: Configured provider model identifier recorded on every result.
    """

    response: httpx.Response
    prompt_version: str
    model_version: str


class LiveTutorStream:
    """Provisional replay of one validated live tutor answer (D-14).

    The live tutor response is one JSON object, so this stream replays the validated `answer_text`
    as fixed-width provisional deltas and ends with exactly one terminal `TutorStreamResult`. No
    provider call happens during iteration, and `close` leaves the collected deltas as an
    interrupted draft rather than a final answer.

    Attributes:
        delta_text: Validated answer text the deltas are cut from.
        result: The validated result the terminal event carries.
    """

    def __init__(self, *, delta_text: str, result: ModelResult[TutorProposal]) -> None:
        """Prepare the replay of one validated generation.

        Args:
            delta_text: Answer text to stream as provisional deltas.
            result: The validated proposal and provenance the terminal event carries.
        """
        self._delta_text = delta_text
        self._result = result
        self._closed = False

    @property
    def delta_text(self) -> str:
        """Return the provisional text this stream replays.

        Returns:
            The validated answer text, which differs from the final answer only when a repair
            changed it.
        """
        return self._delta_text

    @property
    def result(self) -> ModelResult[TutorProposal]:
        """Return the validated result the terminal event will carry.

        Returns:
            The generation's result, before it is emitted.
        """
        return self._result

    def __iter__(self) -> Iterator[TutorStreamEvent]:
        """Yield the provisional deltas and then exactly one terminal validated result.

        Returns:
            An iterator whose deltas come first and whose last value, when the stream was not
            closed, is the single `TutorStreamResult`.
        """
        if self._closed:
            return
        for ordinal, text in enumerate(_delta_chunks(self._delta_text), start=1):
            if self._closed:
                return
            yield TutorTextDelta(ordinal=ordinal, text=text)
        if not self._closed:
            yield TutorStreamResult(result=self._result)

    def close(self) -> None:
        """Stop the stream without producing a terminal result, as a disconnect does."""
        self._closed = True


class LiveGateway:
    """The Deploy OpenAI-compatible Chat Completions gateway behind the `ModelGateway` port.

    The gateway holds one `httpx` client and no authoritative state. It performs one capability
    probe per lifetime (cached after the first call), then answers `generate` and `stream` from the
    versioned prompt tree. It has no commit path: every proposal still travels through the engine's
    change-set and review boundary (ADR-002/ADR-005).

    Attributes:
        The endpoint, model, credential, timeout, retry bound and prompt root are constructor facts
        and are deliberately not exposed as mutable attributes.
    """

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: SecretStr,
        timeout_seconds: int,
        max_retries: int,
        transport: httpx.BaseTransport | None = None,
        prompts_root: Path = PROMPTS_ROOT,
        prompt_version: str = DEFAULT_PROMPT_VERSION,
        before_call: BudgetCheck | None = None,
        on_usage: UsageListener | None = None,
    ) -> None:
        """Prepare one live gateway without contacting a provider.

        Construction validates the endpoint, the model identifier and the bounds; it opens no
        socket, reads no prompt asset and performs no probe. `probe` is the first call that touches
        the provider, and `generate` refuses to run before it.

        Args:
            base_url: Absolute OpenAI-compatible version base URL, for example the Deploy
                `/api/v1` endpoint. It must not embed credentials.
            model: Provider model identifier, for example
                `deepseek-ai/deepseek-v4.1-flash-1017`.
            api_key: Credential held as `SecretStr`. An empty value is accepted for a local
                endpoint that needs no key; the header is then omitted.
            timeout_seconds: Whole-second timeout for every phase of one request.
            max_retries: Transport retries. Only 0 or 1 is accepted; a larger value would be a new
                spend decision rather than a configuration change.
            transport: Optional `httpx` transport, which the mocked-transport suite supplies.
            prompts_root: Directory holding the versioned `tasks/` prompt tree.
            prompt_version: Pinned prompt version directory, for example `v1`.
            before_call: Ledger check invoked before every attempt, including a retry. LIVE.02
                supplies it. Without it, a retry after a possibly-billed attempt is refused.
            on_usage: Listener told the exact usage of every completion, cached tokens included.

        Raises:
            ValueError: If the base URL is not an absolute credential-free `http(s)` URL, the model
                is blank, the timeout is not positive, or the retry bound is outside 0..1.
        """
        parts = urlsplit(base_url.strip())
        if (
            parts.scheme not in {"http", "https"}
            or not parts.netloc
            or "@" in parts.netloc
            or parts.query
            or parts.fragment
        ):
            raise ValueError(
                "base_url must be an absolute http or https URL without credentials, a query or a "
                "fragment"
            )
        if not model.strip():
            raise ValueError("model must be a non-empty provider model identifier")
        if timeout_seconds < 1:
            raise ValueError("timeout_seconds must be positive")
        if not 0 <= max_retries <= MAX_LIVE_RETRIES:
            raise ValueError(
                "max_retries must be 0 or 1; the live adapter makes at most one bounded retry"
            )
        if re.fullmatch(PROMPT_VERSION_PATTERN, prompt_version) is None:
            raise ValueError(
                f"prompt_version {prompt_version!r} must match {PROMPT_VERSION_PATTERN}"
            )
        self._endpoint = f"{base_url.strip().rstrip('/')}{CHAT_COMPLETIONS_PATH}"
        self._model = model.strip()
        self._deploy_deepseek = (
            is_deploy_endpoint(base_url) and self._model in DEPLOY_DEEPSEEK_ALIASES
        )
        self._api_key = api_key
        self._max_retries = max_retries
        self._prompts_root = prompts_root.resolve()
        self._prompt_version = prompt_version
        self._before_call = before_call
        self._on_usage = on_usage
        self._probe: LiveProbeRecord | None = None
        self._probe_lock = Lock()
        self._prompt_cache: dict[str, str] = {}
        self._client = httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
        )

    def close(self) -> None:
        """Close the underlying HTTP client and release its connections."""
        self._client.close()

    def capabilities(self) -> Capabilities:
        """Return the measured capability record, or the declared one before the probe.

        Returns:
            The probed record once `probe` has run; otherwise a declaration with `probed=False` that
            claims no streaming, JSON mode or token accounting. A caller can therefore never mistake
            a documented compatibility note for a measurement.
        """
        probe = self._probe
        if probe is None:
            return declared_live_capabilities(self._model)
        return probe.to_capabilities()

    @property
    def probe_record(self) -> LiveProbeRecord | None:
        """Return the cached probe measurement, or `None` before the probe runs.

        Returns:
            The measured facts, including the closed findings and the probe's own usage.
        """
        return self._probe

    def probe(self) -> LiveProbeRecord:
        """Measure Deploy's compatibility with bounded synthetic calls and cache the result.

        The probe asks each question separately, because a 400 for a combined request could not say
        which field was refused: a baseline completion proves `max_tokens` acceptance and the usage
        fields, then JSON mode, the `developer` role, `reasoning_effort` and streaming are measured
        one at a time. Every call uses a tiny synthetic prompt and a small completion budget, so the
        whole probe costs a fraction of a cent. Findings are recorded rather than traded for a
        silent fallback.

        Returns:
            The measured record, which `capabilities` renders as the port's record.

        Raises:
            LiveProviderError: When a transport or mandatory compatibility failure stops the probe,
                when the provider answers for a different model, or when `max_tokens` is refused.
        """
        with self._probe_lock:
            if self._probe is not None:
                return self._probe
            record = self._run_probe()
            self._probe = record
            findings = ",".join(finding.value for finding in record.findings) or "none"
            _LOGGER.info(
                "live_gateway.probe model=%s findings=%s usage_unknown=%s",
                record.model,
                findings,
                record.usage.unknown,
            )
            return record

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Stream the validated tutor answer as provisional deltas and one terminal result.

        The live tutor response is one JSON object, so this method performs the same validated
        generation `generate` does and replays its answer text. Provider SSE support is measured by
        the probe for the live transport work, but it is not used here: splitting a JSON object into
        provisional answer text would expose JSON syntax as if it were the answer, and ADR-010 makes
        only the terminal validated result authoritative.

        Args:
            task: Task slug; only `tutor` has a streamed result the runtime can validate.
            context: Prompt-ready engine context. Untrusted data (T09): never parsed, logged or
                echoed.
            limits: Generation budget, including the single permitted repair.

        Returns:
            A stream of provisional deltas followed by exactly one validated result.

        Raises:
            NotImplementedError: When the task is not `tutor`.
            LiveProviderError: When the provider, probe or budget check refuses the generation.
            ModelGatewayError: When the response and the single permitted repair both fail the
                validation path.
            MissingFixtureError: When the pinned prompt asset is absent.
        """
        if task != STREAM_TASK:
            raise NotImplementedError(
                f"the live gateway has no streamed task {task!r}; ADR-010 makes 'tutor' the one "
                "streamed surface"
            )
        result = self.generate(task, context, TutorProposal, limits)
        return LiveTutorStream(delta_text=result.output.answer_text, result=result)

    def open_diagnostic_stream(
        self,
        task: str,
        context: str,
        limits: GenerationLimits,
        body_members: Mapping[str, object] | None = None,
    ) -> DiagnosticStreamAttempt:
        """Send the buffered generation request with two streaming members, leaving it unread.

        INF-C03 measures the provider's own time to first answer delta, which the buffered call
        cannot show. This method is that diagnostic transport's only seam into the adapter: it
        applies the same probe gate, endpoint, headers, timeout, model, output ceiling and budget
        check `generate` applies, builds the body with the same request builder and adds exactly
        the two members an OpenAI-compatible stream needs (`stream` and
        `stream_options.include_usage`). It makes no retry, because a diagnostic observes one
        call and a retried call would misattribute the provider's latency. Nothing in `probe`,
        `generate` or `stream` calls it, so the buffered path is unchanged.

        `body_members` is the one additive parameter, and it exists for the benchmark's diagnostic
        arm and the owner-directed live experiment rather than for the product path: the
        application never supplies it, and both `generate` and this method send no reasoning
        member when it is `None`. The mapping is closed to the documented reasoning member and the
        published reasoning vocabulary and is merged by the shared request builder, so the model,
        the messages, the token ceiling and the response format cannot be overridden.

        Args:
            task: Task slug selecting the versioned prompt asset.
            context: Prompt-ready engine context. Untrusted data (T09): it becomes the same one
                user message and is never parsed, logged or echoed.
            limits: Generation budget. `max_output_tokens` becomes the request's `max_tokens`.
            body_members: Optional closed mapping of the documented reasoning member to a
                published reasoning effort. `None`, the default, sends no reasoning member.

        Returns:
            The unread response and the provenance its result would record.

        Raises:
            LiveProviderError: When the probe has not run, the budget check refuses the call, the
                transport fails, or the provider answers a non-2xx status. The failure carries the
                same closed kind and status the buffered path would carry, without a retry.
            ValueError: If `max_output_tokens` exceeds Deploy's documented completion ceiling, or
                `body_members` carries anything outside the closed diagnostic mapping.
            MissingFixtureError: When the pinned prompt asset is absent.
        """
        probe = self._require_probe()
        if not probe.supports_max_tokens:
            raise LiveProviderError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                "the capability probe recorded that the provider refuses max_tokens; an unbounded "
                "completion is not allowed, so the diagnostic stream does not run",
                kind=LiveFailureKind.PROBE_MISMATCH,
            )
        if limits.max_output_tokens > DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS:
            raise ValueError(
                f"max_output_tokens {limits.max_output_tokens} exceeds Deploy's documented "
                f"{DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS}-token completion ceiling; a diagnostic "
                "stream must ask for the same bounded completion the buffered call asks for."
            )
        body = self._request_body(self._prompt_text(task), context, limits, probe, body_members)
        self._check_budget()
        request = self._client.build_request(
            "POST",
            self._endpoint,
            json={**body, "stream": True, "stream_options": {"include_usage": True}},
            headers=self._headers(),
        )
        # The transport failures are mapped exactly as `_attempt` maps them, without a retry: a
        # diagnostic reads one attempt, and `retryable` is cleared so no caller can repeat it.
        try:
            response = self._client.send(request, stream=True)
        except httpx.ConnectTimeout as exc:
            raise self._error(LiveFailureKind.CONNECTION, None, retryable=False) from exc
        except httpx.ConnectError as exc:
            raise self._error(LiveFailureKind.CONNECTION, None, retryable=False) from exc
        except httpx.TimeoutException as exc:
            raise self._error(LiveFailureKind.TIMEOUT, None, retryable=False) from exc
        except httpx.TransportError as exc:
            raise self._error(LiveFailureKind.CONNECTION, None, retryable=False) from exc
        except httpx.HTTPError as exc:
            raise self._error(LiveFailureKind.REQUEST_REJECTED, None, retryable=False) from exc
        if not 200 <= response.status_code < 300:
            status = response.status_code
            # The body is never read, so the response is released here and the classified status
            # is the whole outcome.
            response.close()
            status_kind, _, _ = _classify_status(status)
            raise self._error(status_kind, status, retryable=False)
        return DiagnosticStreamAttempt(
            response=response,
            prompt_version=self._prompt_version,
            model_version=self._model,
        )

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
        body_members: Mapping[str, object] | None = None,
    ) -> ModelResult[ProposalT]:
        """Produce one validated proposal from the live provider.

        Args:
            task: Task slug selecting the versioned prompt asset.
            context: Prompt-ready engine context. Untrusted data (T09): it becomes one user message
                and is never parsed, logged or echoed.
            output_schema: Strict proposal model the response must satisfy.
            limits: Generation budget. `max_output_tokens` becomes the request's `max_tokens`;
                `max_repairs` allows at most one validation repair.
            body_members: Optional closed mapping carrying the documented reasoning member. It is
                for the benchmark's diagnostic arm and an owner-directed live experiment: a caller
                that names a published effort replaces the minimum this method sends by default.
                The single permitted repair repeats the same member.

        Returns:
            The validated proposal with its prompt version, model version, aggregate usage and
            repair count.

        Raises:
            LiveProviderError: When the probe has not run, the provider or budget check refuses a
                call, or `max_tokens` is unsupported.
            ModelGatewayError: `INVALID_MODEL_OUTPUT` when the response and the single permitted
                repair both fail the validation path.
            MissingFixtureError: When the pinned prompt asset is absent.
            TypeError: If `output_schema` is not a `StrictModel` subclass.
            ValueError: If `max_output_tokens` exceeds Deploy's documented completion ceiling, or
                `body_members` carries anything outside the closed request-body mapping.
        """
        _require_strict_model_subclass(output_schema)
        probe = self._require_probe()
        if not probe.supports_max_tokens:
            raise LiveProviderError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                "the capability probe recorded that the provider refuses max_tokens; an unbounded "
                "completion is not allowed, so live work stops",
                kind=LiveFailureKind.PROBE_MISMATCH,
            )
        if limits.max_output_tokens > DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS:
            raise ValueError(
                f"max_output_tokens {limits.max_output_tokens} exceeds Deploy's documented "
                f"{DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS}-token completion ceiling; the caller must "
                "request a bounded completion rather than have the provider refuse it."
            )
        prompt = self._prompt_text(task)
        body = self._request_body(prompt, context, limits, probe, body_members)
        if probe.supports_reasoning_effort and REASONING_EFFORT_MEMBER not in body:
            # The reasoning channel bills against the same completion budget, and an unstated effort
            # let one measured analysis call generate tens of thousands of reasoning tokens and
            # outrun the transport's read window. The lowest published effort keeps a whole stage
            # inside the budget; a caller that named another published value keeps it.
            body[REASONING_EFFORT_MEMBER] = LOW_REASONING_EFFORT
        completion = self._completion(body)
        if completion is None:
            # `allow_rejection` is False, so the request loop raises instead of returning None.
            raise LiveProviderError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                _failure_message(LiveFailureKind.MALFORMED_RESPONSE, None),
                kind=LiveFailureKind.MALFORMED_RESPONSE,
            )
        reported: list[ProviderUsage] = [completion.usage]
        first = _validate(output_schema, completion.content)
        if not isinstance(first, _InvalidOutput):
            return self._result(task, output_schema, first, reported, repairs=0)
        if limits.max_repairs < 1:
            self._log_invalid(task, output_schema.__name__, [first])
            raise self._invalid_output(task, output_schema.__name__, [first])
        repaired_completion = self._completion(
            self._repair_body(body, completion.content, _repair_instruction(first))
        )
        if repaired_completion is None:
            raise LiveProviderError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                _failure_message(LiveFailureKind.MALFORMED_RESPONSE, None),
                kind=LiveFailureKind.MALFORMED_RESPONSE,
            )
        reported.append(repaired_completion.usage)
        repaired = _validate(output_schema, repaired_completion.content)
        if isinstance(repaired, _InvalidOutput):
            self._log_invalid(task, output_schema.__name__, [first, repaired])
            raise self._invalid_output(task, output_schema.__name__, [first, repaired])
        return self._result(task, output_schema, repaired, reported, repairs=1)

    def _run_probe(self) -> LiveProbeRecord:
        """Run the one bounded compatibility measurement.

        Returns:
            The measured record with the aggregate usage of every probe completion.

        Raises:
            LiveProviderError: When a mandatory call fails or the provider names another model.
        """
        baseline_body = self._probe_body()
        baseline = self._completion(baseline_body)
        if baseline is None:
            raise LiveProviderError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                _failure_message(LiveFailureKind.MALFORMED_RESPONSE, None),
                kind=LiveFailureKind.MALFORMED_RESPONSE,
            )
        expected_model = DEPLOY_DEEPSEEK_MODEL if self._deploy_deepseek else self._model
        if baseline.reported_model is not None and baseline.reported_model not in {
            self._model,
            expected_model,
        }:
            raise LiveProviderError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                f"the live provider answered for model {baseline.reported_model!r} instead of the "
                f"configured {self._model!r}; D-19 treats a model mismatch as a finding and a stop",
                kind=LiveFailureKind.MODEL_MISMATCH,
            )
        reported: list[ProviderUsage] = [baseline.usage]
        json_mode = False
        developer_completion = None
        # Deploy DeepSeek returns HTTP 500 for native JSON mode and does not advertise the
        # developer role. Prompted JSON still goes through the existing strict schema and repair.
        if not self._deploy_deepseek:
            json_completion = self._completion(
                {**baseline_body, "response_format": {"type": "json_object"}},
                allow_rejection=True,
            )
            json_mode = json_completion is not None and _is_json_object(json_completion.content)
            if json_completion is not None:
                reported.append(json_completion.usage)
            developer_completion = self._completion(
                {
                    **baseline_body,
                    "messages": [
                        {"role": "developer", "content": PROBE_SYSTEM_PROMPT},
                        {"role": "user", "content": PROBE_USER_PROMPT},
                    ],
                },
                allow_rejection=True,
            )
            if developer_completion is not None:
                reported.append(developer_completion.usage)
        reasoning_completion = self._completion(
            {**baseline_body, REASONING_EFFORT_MEMBER: LOW_REASONING_EFFORT},
            allow_rejection=True,
        )
        if reasoning_completion is not None:
            reported.append(reasoning_completion.usage)
        stream_body = {**baseline_body, "stream": True}
        stream_probe, stream_rejected = self._request(
            {**stream_body, "stream_options": {"include_usage": True}},
            parse=_parse_stream_probe,
            allow_rejection=True,
        )
        reports_stream_usage = (
            not stream_rejected and stream_probe is not None and stream_probe.reports_usage
        )
        if stream_rejected:
            # `stream_options` was refused, which does not prove `stream` itself is unsupported.
            # One bounded second call measures streaming without the usage option; its usage stays
            # unknown rather than being inferred from the rejected request.
            stream_probe, stream_rejected = self._request(
                stream_body, parse=_parse_stream_probe, allow_rejection=True
            )
        supports_streaming = (
            not stream_rejected and stream_probe is not None and stream_probe.supported
        )
        if not stream_rejected and stream_probe is not None:
            # A successful stream that reported no usage still consumed tokens, so the aggregate
            # records it as unknown rather than silently omitting the call (T30).
            reported.append(stream_probe.usage or ProviderUsage.unreported())
        return LiveProbeRecord(
            model=self._model,
            supports_json_mode=json_mode,
            supports_streaming=supports_streaming,
            reports_stream_usage=reports_stream_usage,
            supports_developer_role=developer_completion is not None,
            supports_reasoning_effort=reasoning_completion is not None,
            supports_max_tokens=True,
            reports_prompt_tokens=baseline.usage.input_tokens is not None,
            reports_completion_tokens=baseline.usage.output_tokens is not None,
            reports_cached_input_tokens=baseline.usage.cached_input_tokens is not None,
            usage=_aggregate_usage(reported),
        )

    def _probe_body(self) -> dict[str, object]:
        """Build the synthetic baseline probe request.

        Returns:
            A Chat Completions body that carries only the provider, the synthetic prompt and the
            bounded completion budget.
        """
        return {
            "model": self._model,
            "messages": [{"role": "user", "content": PROBE_USER_PROMPT}],
            "max_tokens": PROBE_MAX_OUTPUT_TOKENS,
        }

    def _request_body(
        self,
        prompt: str,
        context: str,
        limits: GenerationLimits,
        probe: LiveProbeRecord,
        body_members: Mapping[str, object] | None = None,
    ) -> dict[str, object]:
        """Build one generation request from the pinned prompt and the caller's budget.

        Args:
            prompt: Versioned prompt asset text, already read.
            context: Untrusted engine context.
            limits: Caller budget; only the output-token ceiling is sent.
            probe: Measured capabilities selecting the optional request fields.
            body_members: Optional closed mapping of the one reasoning member the benchmark's
                diagnostic arm or the owner-directed live experiment adds. `None`, the default,
                sends no member.

        Returns:
            The Chat Completions body. A validated extra member is merged after the model, the
            messages and the budget, and before `response_format`, so it cannot override a core
            member; a default request carries none. The developer role is never sent: the probe
            records it and the adapter relies on it nowhere. `response_format` is included only
            when the probe measured JSON mode. `stream` and `stream_options` are included only when
            the probe measured streaming, because a non-streamed completion sends no bytes for the
            whole generation and the provider's CDN edge closes a response that stays silent for
            60 s; `include_usage` keeps the usage figures the spend ledger needs on that transport.

        Raises:
            ValueError: If `body_members` carries anything outside the closed request-body
                mapping; see `_closed_body_members`.
        """
        body: dict[str, object] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": context},
            ],
            "max_tokens": limits.max_output_tokens,
        }
        body.update(_closed_body_members(body_members))
        if probe.supports_json_mode:
            body["response_format"] = {"type": "json_object"}
        if probe.supports_streaming:
            # A non-streamed completion sends nothing until it is finished, and the provider's CDN
            # edge closes a response that produces no bytes within 60 s; a stream keeps bytes
            # flowing for the whole generation, and `include_usage` keeps the ledger's figures.
            body["stream"] = True
            body["stream_options"] = {"include_usage": True}
        return body

    def _repair_body(
        self, body: Mapping[str, object], previous: str, instruction: str
    ) -> dict[str, object]:
        """Build the one permitted repair request.

        Args:
            body: The first request body, already built.
            previous: The invalid assistant content. It is echoed to the provider as conversation
                history, never to a log or an error.
            instruction: Engine-authored repair instruction for the classified failure. It names a
                rule or an allowlisted schema field and never the invalid response.

        Returns:
            The same request with the invalid answer and the classified repair instruction
            appended.
        """
        messages = body.get("messages")
        if not isinstance(messages, list):
            raise ValueError("a request body always carries a messages list")
        repaired: list[object] = [*messages, {"role": "assistant", "content": previous}]
        repaired.append({"role": "user", "content": instruction})
        return {**body, "messages": repaired}

    def _prompt_text(self, task: str) -> str:
        """Read the pinned prompt asset for one task, caching it after the first read.

        Args:
            task: Task slug; a directory under `tasks/`.

        Returns:
            The prompt asset text.

        Raises:
            ValueError: If the task slug does not match the versioned prompt tree's grammar.
            MissingFixtureError: If the asset is absent or empty. A live deployment without its
                prompt is a setup defect, not model output.
        """
        if re.fullmatch(TASK_SLUG_PATTERN, task) is None:
            raise ValueError(f"task {task!r} must match {TASK_SLUG_PATTERN}")
        cached = self._prompt_cache.get(task)
        if cached is not None:
            return cached
        path = self._prompts_root / "tasks" / task / self._prompt_version / PROMPT_FILENAME
        if not path.is_file():
            raise MissingFixtureError(
                f"missing live prompt asset for task {task!r} at prompt version "
                f"{self._prompt_version!r}: {path}"
            )
        text = path.read_text(encoding="utf-8")
        if not text.strip():
            raise MissingFixtureError(
                f"empty live prompt asset for task {task!r} at prompt version "
                f"{self._prompt_version!r}: {path}"
            )
        self._prompt_cache[task] = text
        return text

    def _require_probe(self) -> LiveProbeRecord:
        """Return the probe record or refuse a live call that has no measurement.

        Returns:
            The cached probe record.

        Raises:
            LiveProviderError: If `probe` has not run, because ADR-013 requires a measured backend
                before any live call.
        """
        probe = self._probe
        if probe is None:
            raise LiveProviderError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                _failure_message(LiveFailureKind.UNPROBED, None),
                kind=LiveFailureKind.UNPROBED,
            )
        return probe

    def _headers(self) -> dict[str, str]:
        """Build the request headers, reading the credential only for this request.

        Returns:
            JSON content headers and, when a key is configured, the bearer header. The value is
            never logged or attached to an error.
        """
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        key = self._api_key.get_secret_value()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def _check_budget(self) -> None:
        """Invoke the caller's ledger check, if one was supplied.

        Raises:
            RolewardError: Whatever the budget check raises, unchanged. LIVE.02 raises
                `BUDGET_EXCEEDED` when the remaining balance cannot cover the call.
        """
        if self._before_call is not None:
            self._before_call()

    def _notify_usage(self, usage: ProviderUsage) -> None:
        """Report one completion's usage to the caller's ledger listener.

        Args:
            usage: The figures the provider reported for the call, cached tokens included.

        Raises:
            Exception: Whatever the listener raises, unchanged; a ledger that cannot record spend
                must stop the operation rather than lose the charge.
        """
        if self._on_usage is not None:
            self._on_usage(usage)

    def _completion(
        self, body: Mapping[str, object], *, allow_rejection: bool = False
    ) -> _Completion | None:
        """Send one Chat Completions request and parse the response.

        Args:
            body: Complete Chat Completions body.
            allow_rejection: When True, a 400 or 422 returns `None` instead of raising. Only the
                compatibility probe uses it, to read a refused optional field as a finding.

        Returns:
            The parsed completion, or `None` when a rejection was allowed.

        Raises:
            LiveProviderError: When the provider, transport or budget check refuses the request.
        """
        completion, rejected = self._request(
            body,
            parse=_parse_completion,
            allow_rejection=allow_rejection,
            malformed_shape=_completion_shape,
        )
        if rejected:
            return None
        if completion is None:
            # The request loop raises on a malformed 2xx body, so this is unreachable from typed
            # paths; it keeps the return type honest without an assertion in production.
            raise LiveProviderError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                _failure_message(LiveFailureKind.MALFORMED_RESPONSE, None),
                kind=LiveFailureKind.MALFORMED_RESPONSE,
            )
        # Notify before validation so a completion that is later refused for bad content still
        # records its spend.
        self._notify_usage(completion.usage)
        return completion

    def _request[T](
        self,
        body: Mapping[str, object],
        *,
        parse: Callable[[httpx.Response], T | None],
        allow_rejection: bool = False,
        malformed_shape: Callable[[httpx.Response], MalformedCompletionShape] | None = None,
    ) -> tuple[T | None, bool]:
        """Perform one request with at most one bounded retry.

        Args:
            body: Complete Chat Completions body.
            parse: Callback that turns a 2xx response into a value, or `None` if it is malformed.
            allow_rejection: When True, a 400 or 422 returns `(None, True)`; otherwise it fails.
            malformed_shape: Optional summariser for a refused 2xx body. Only the completion
                parser supplies one, because only it has a shape a reviewer can diagnose; the
                summary carries key names, types and counts, never content.

        Returns:
            `(value, False)` for a parsed 2xx response, or `(None, True)` for an allowed rejection.

        Raises:
            LiveProviderError: When the attempt fails and no permitted retry remains.
        """
        retries = 0
        while True:
            self._check_budget()
            exchange = self._attempt(body)
            failure: LiveProviderError
            may_be_billed = exchange.may_be_billed
            if exchange.response is not None and 200 <= exchange.response.status_code < 300:
                value = parse(exchange.response)
                if value is not None:
                    return value, False
                shape = malformed_shape(exchange.response) if malformed_shape is not None else None
                failure = self._error(
                    LiveFailureKind.MALFORMED_RESPONSE,
                    exchange.response.status_code,
                    retryable=True,
                    malformed_shape=shape,
                )
                may_be_billed = True
            elif exchange.response is not None and allow_rejection and exchange.feature_rejected:
                return None, True
            else:
                failure = exchange.failure or self._error(
                    LiveFailureKind.MALFORMED_RESPONSE, None, retryable=True
                )
            can_retry = failure.retryable and retries < self._max_retries
            if can_retry and may_be_billed and self._before_call is None:
                # A possibly-billed attempt may not be repeated without a fresh budget check.
                can_retry = False
            if not can_retry:
                failure.retryable = False
                _LOGGER.warning(
                    "live_gateway.provider_failure kind=%s status=%s",
                    failure.kind.value,
                    failure.status,
                )
                raise failure
            retries += 1

    def _attempt(self, body: Mapping[str, object]) -> _Exchange:
        """Perform exactly one HTTP request, without retrying.

        Args:
            body: Complete Chat Completions body.

        Returns:
            The exchange, including the typed failure for a non-2xx response.

        Raises:
            LiveProviderError: Never; transport failures are returned as a typed failure so the
                caller can decide whether a retry is permitted.
        """
        response: httpx.Response | None = None
        kind: LiveFailureKind | None = None
        may_be_billed = False
        try:
            response = self._client.post(
                self._endpoint,
                json=dict(body),
                headers=self._headers(),
            )
        except httpx.ConnectTimeout:
            kind = LiveFailureKind.CONNECTION
        except httpx.ConnectError:
            kind = LiveFailureKind.CONNECTION
        except httpx.TimeoutException:
            kind = LiveFailureKind.TIMEOUT
            may_be_billed = True
        except httpx.TransportError:
            kind = LiveFailureKind.CONNECTION
            may_be_billed = True
        except httpx.HTTPError:
            kind = LiveFailureKind.REQUEST_REJECTED
            may_be_billed = True
        if kind is not None:
            return _Exchange(
                response=None,
                failure=self._error(kind, None, retryable=True),
                may_be_billed=may_be_billed,
                feature_rejected=False,
            )
        if response is None:
            return _Exchange(
                response=None,
                failure=self._error(LiveFailureKind.MALFORMED_RESPONSE, None, retryable=True),
                may_be_billed=True,
                feature_rejected=False,
            )
        status = response.status_code
        if 200 <= status < 300:
            return _Exchange(
                response=response,
                failure=None,
                may_be_billed=True,
                feature_rejected=False,
            )
        status_kind, retryable, status_may_be_billed = _classify_status(status)
        return _Exchange(
            response=response,
            failure=self._error(status_kind, status, retryable=retryable),
            may_be_billed=status_may_be_billed,
            feature_rejected=status in {400, 422},
        )

    def _error(
        self,
        kind: LiveFailureKind,
        status: int | None,
        *,
        retryable: bool,
        malformed_shape: MalformedCompletionShape | None = None,
    ) -> LiveProviderError:
        """Build one redacted provider failure from a closed kind and a status.

        Args:
            kind: Closed reason code.
            status: HTTP status, or `None` when no response existed.
            retryable: Whether a retry of the same request is permitted.
            malformed_shape: Text-free structure of a refused 2xx body, when one was measured.

        Returns:
            The typed failure. It carries no provider body, prompt, response text or credential.
        """
        return LiveProviderError(
            ErrorCode.PROVIDER_UNAVAILABLE,
            _failure_message(kind, status),
            kind=kind,
            status=status,
            retryable=retryable,
            malformed_shape=malformed_shape,
        )

    def _result[ProposalT: StrictModel](
        self,
        task: str,
        output_schema: type[ProposalT],
        output: ProposalT,
        reported: Sequence[ProviderUsage],
        *,
        repairs: int,
    ) -> ModelResult[ProposalT]:
        """Build one successful result and record one safe log line.

        Args:
            task: Task slug.
            output_schema: Output model class, for the safe log line.
            output: Validated proposal.
            reported: Usage of every call this generation made, in call order.
            repairs: Repair calls used, 0 or 1.

        Returns:
            The result carrying the aggregate usage and the adapter's resolved model identifier.
        """
        usage = _aggregate_usage(reported)
        _LOGGER.info(
            "live_gateway.generate task=%s prompt_version=%s output_schema=%s repairs=%d "
            "usage_unknown=%s",
            task,
            self._prompt_version,
            output_schema.__name__,
            repairs,
            usage.unknown,
        )
        return ModelResult(
            output=output,
            prompt_version=self._prompt_version,
            model_version=self._model,
            usage=usage,
            repairs=repairs,
        )

    def _log_invalid(
        self, task: str, output_schema: str, refusals: Sequence[_InvalidOutput]
    ) -> None:
        """Record one safe log line for a generation that exhausted its attempts.

        Args:
            task: Task slug.
            output_schema: Output model class name.
            refusals: One classified refusal per attempt, in call order. Only the closed failure
                kind and repair category are logged; no prompt, context, model text, field value or
                allowlisted field name is ever attached.
        """
        _LOGGER.warning(
            "live_gateway.generate_invalid task=%s prompt_version=%s output_schema=%s attempts=%d "
            "failure_kinds=%s repair_categories=%s",
            task,
            self._prompt_version,
            output_schema,
            len(refusals),
            ",".join(refusal.kind for refusal in refusals),
            ",".join(refusal.category.value for refusal in refusals),
        )

    def _invalid_output(
        self, task: str, output_schema: str, refusals: Sequence[_InvalidOutput]
    ) -> ModelGatewayError:
        """Build the port's invalid-output failure after every permitted attempt failed.

        Args:
            task: Task slug.
            output_schema: Output model class name.
            refusals: One classified refusal per attempt, in call order.

        Returns:
            The typed failure with only the port's allowlisted, engine-chosen details. The repair
            category is the adapter's own refinement of `schema`, and the port's detail allowlist
            is closed, so it travels in the log line rather than in this error.
        """
        return ModelGatewayError(
            ErrorCode.INVALID_MODEL_OUTPUT,
            f"model output for task {task!r} did not satisfy {output_schema} after "
            f"{len(refusals)} attempt(s) at prompt version {self._prompt_version!r}",
            details={
                "task": task,
                "prompt_version": self._prompt_version,
                "output_schema": output_schema,
                "attempts": len(refusals),
                "failure_kind": refusals[-1].kind,
            },
        )


class ProbeOnFirstCall:
    """Measure the live backend on its first generation, then serve every call from it.

    ADR-013 requires a measured backend before any live call, and `LiveGateway` enforces that by
    refusing a generation until `probe` has run. Something has to run it, and doing so in a
    constructor would make building the application contact the provider — `create_app` must stay
    offline so `--check` can prove the wiring without a socket. This wrapper supplies the
    measurement at the moment the first generation needs it instead: the probe runs once, under a
    lock, before that call is delegated, and a probe failure propagates unchanged while leaving the
    next call free to measure again.

    Capabilities are forwarded without measuring, because the live adapter's declared record is
    safe to read before the probe and the engine reads it while planning a generation.

    Attributes:
        _gateway: The live adapter every call is delegated to.
        _lock: Serialises the one probe so two concurrent first calls cannot measure twice.
        _probed: Whether this process has already completed the probe.
    """

    def __init__(self, gateway: LiveGateway) -> None:
        """Wrap one live adapter without contacting the provider.

        Args:
            gateway: Constructed live adapter. Its own constructor opens no socket, so wrapping it
                adds no start-up call.
        """
        self._gateway = gateway
        self._lock = Lock()
        self._probed = False

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Probe once, then produce one validated proposal through the live adapter.

        Args:
            task: Task slug selecting the versioned prompt asset.
            context: Prompt-ready engine context; untrusted data.
            output_schema: Strict model the response must satisfy.
            limits: Generation budget, including the single permitted repair.

        Returns:
            The live adapter's validated proposal.

        Raises:
            RolewardError: Whatever the probe raises when the provider cannot be measured.
            ModelGatewayError: When the response and its single permitted repair both fail.
        """
        self._measure()
        return self._gateway.generate(task, context, output_schema, limits)

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Probe once, then stream the one task the live adapter streams.

        Args:
            task: Task slug; only `tutor` is streamed.
            context: Prompt-ready engine context; untrusted data.
            limits: Generation budget, including the single permitted repair.

        Returns:
            The live adapter's tutor stream.

        Raises:
            RolewardError: Whatever the probe raises when the provider cannot be measured.
            ModelGatewayError: When the response and its single permitted repair both fail.
            NotImplementedError: When the task is not the streamed one.
        """
        self._measure()
        return self._gateway.stream(task, context, limits)

    def capabilities(self) -> Capabilities:
        """Return the live adapter's capability record without measuring it.

        Returns:
            The declared record before the probe, or the measured one afterwards.
        """
        return self._gateway.capabilities()

    def _measure(self) -> None:
        """Run the probe once, serialising concurrent first calls.

        Raises:
            RolewardError: Whatever the adapter's probe raises. The flag is set only after a
                successful measurement, so a failed probe is retried by the next call rather than
                leaving the process permanently unusable.
        """
        if self._probed:
            return
        with self._lock:
            if self._probed:
                return
            self._gateway.probe()
            self._probed = True
