"""The transport-free model gateway seam the engine depends on.

Engine Spec section 2.2 fixes the logical interface (`generate`, `stream`, `capabilities`) and
Technical Design section 5 fixes what each member must record. This module holds the protocol and
its data types only, and imports nothing but the standard library and `roleward.engine.contracts`,
so the engine, the offline scripted gateway and a future OpenAI-compatible adapter share one shape
while the engine stays free of any transport dependency (ADR-005).

It also owns the three vocabularies a caller and an adapter must spell the same way: the task-slug
and prompt-version grammar of the versioned prompt tree, and the Engine Spec section 4.4 ceilings
for one extraction call and one initial analysis attempt. Those numbers are experiment settings
rather than provider guarantees, so they live beside the budget type that enforces them instead of
being copied into every runtime service that needs one.

The tutor stream contract lives here too, because ADR-010 (D-14) made provisional streaming a port
concern rather than a transport one: `TutorStream` emits provisional `text_delta` events and exactly
one terminal validated result, and only that result may be committed. The shape is deliberately two
event types instead of one union with a nullable verdict, so a consumer cannot finalise a turn from
deltas, and a stream that is closed early leaves the collected text as an interrupted draft.

Two failure families are deliberately separate (plan section 7):

* `ModelGatewayError` reports model output the engine will not accept. It is a D-06
  `ProviderFailure` (B5 moved the base and its families to
  `roleward.engine.runtime.errors`) and adds the one thing this port needs: a redaction allowlist of
  its own, so the details it may carry are the gateway's task, prompt version, output schema, call
  index, attempts and failure kind rather than the engine-wide D-06 set. The code is still a closed
  `ErrorCode`, so the runtime facade can translate it into a typed operation failure without
  inspecting a provider message.
* A missing fixture is a test-setup defect, not model output, so it is *not* this error. The
  scripted adapter in `roleward.adapters.llm.scripted` raises `MissingFixtureError` for it and the
  facade must let that propagate as a defect rather than map it to a learner-facing failure.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import ClassVar, Final, Literal, Protocol

from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.notebook import TutorProposal
from roleward.engine.runtime.errors import ErrorDetails, ProviderFailure

#: Closed set of ways one model response can fail the documented validation path.
#:
#: `json_syntax` is unparseable text, `schema` is JSON that violates the strict output model
#: (including unknown or missing fields) and `business_rule` is a schema-valid proposal that a
#: semantic rule rejects. The vocabulary is closed because these kinds reach error details and log
#: records; free-form text from a provider never does.
type FailureKind = Literal["json_syntax", "schema", "business_rule"]

#: Task slugs name a directory under the versioned prompt tree, so they follow its grammar.
#:
#: A caller chooses the slug and two surfaces read it — the gateway that resolves a prompt and the
#: operation run that records which task produced a result — so the grammar is stated once, here.
TASK_SLUG_PATTERN: Final[str] = r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$"

#: Prompt versions are version directories (`v1`, `v2`, ...); `v0`, `v01` and free text stay out.
PROMPT_VERSION_PATTERN: Final[str] = r"^v[1-9][0-9]*$"

#: Engine Spec section 4.4 ceiling on prompt tokens for one extraction/assessment call.
MAX_EXTRACTION_CONTEXT_TOKENS: Final[int] = 8_000

MAX_EXTRACTION_OUTPUT_TOKENS: Final[int] = 65_536
"""Owner-approved deviation from Engine Spec §4.4's 2,000 output tokens.

The live provider counts reasoning against the same budget as visible output: the large prompt
returned empty visible content at every ceiling up to 32,768 and answered at 64,000. The owner set
2^16 = 65,536, so the bound is a power of two larger than the datum that answered. ADR-013 governs
this implementation ceiling until a specification revision incorporates the owner decision.
"""

#: Engine Spec section 4.4 ceiling on model calls for one initial analysis run.
MAX_ANALYSIS_CALLS: Final[int] = 12

#: ADR-005 and Engine Spec section 4.4: at most one schema-repair call per operation.
MAX_SCHEMA_REPAIRS: Final[int] = 1

#: Engine Spec section 4.4: at most two transient retries per operation, inside the same budget.
MAX_TRANSIENT_RETRIES: Final[int] = 2

#: Detail keys a `ModelGatewayError` may carry.
#:
#: The allowlist is the redaction boundary (T09): every key holds an engine-chosen identifier, a
#: version string or a count, so an error can be logged and shown without risking prompt, context
#: or model text. Adding a key means proving the new value cannot carry untrusted text.
ERROR_DETAIL_KEYS: Final[frozenset[str]] = frozenset(
    {
        "task",
        "prompt_version",
        "output_schema",
        "call_index",
        "attempts",
        "failure_kind",
    }
)


class ModelGatewayError(ProviderFailure):
    """Model output the engine refuses to accept, with a closed code and safe details.

    A D-06 `ProviderFailure` (B5): callers catch the family, while this port keeps its own narrower
    redaction allowlist because the gateway's facts are not all on the engine-wide detail list. The
    engine never retries past the gateway's own bounded repair, and the details here are
    deliberately poor for debugging model quality: they say which task, prompt version and output
    schema failed and how, never what the model said. A learner-facing failure must be explainable
    without disclosing content, and the raw text stays untrusted (Engine Spec section 10).

    Attributes:
        code: Closed error code; `INVALID_MODEL_OUTPUT` after the single permitted repair failed.
        message: Safe human-readable summary containing no prompt, context or model text.
        details: Immutable mapping whose keys are all in `ERROR_DETAIL_KEYS`.
        retryable: False for every output-validation failure. A later live adapter may raise the
            same type with `retryable=True` for a transient provider failure, which is a different
            condition and is why the field exists despite always being false here.
    """

    #: The port's own allowlist, not the D-06 set: these keys name engine-chosen values only.
    detail_keys: ClassVar[frozenset[str]] = ERROR_DETAIL_KEYS

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        details: ErrorDetails | None = None,
        retryable: bool = False,
    ) -> None:
        """Build a gateway failure from a closed code, safe text and allowlisted details.

        Args:
            code: Closed error code the runtime facade translates into an operation failure.
            message: Safe summary text; it must not quote prompt, context or model content.
            details: Optional structured facts; keys are checked against `ERROR_DETAIL_KEYS`.
            retryable: Whether the caller may retry the same request. Defaults to False because
                output-validation failures never become valid on a retry the gateway controls.

        Raises:
            ValueError: If `message` is empty, a detail key is not allowlisted, or a detail value
                is a bool, a negative integer or not a string or integer.
        """
        super().__init__(code, message, details=details, retryable=retryable)


@dataclass(frozen=True, slots=True)
class GenerationLimits:
    """Budget the caller allows one generation call.

    The engine asks for a bounded, attributable request rather than an open-ended one (Engine Spec
    section 10, Technical Design section 5). Token limits have no defaults on purpose: inventing a
    number would silently become policy. `max_repairs` defaults to the one bounded repair
    `MAX_SCHEMA_REPAIRS` allows and cannot exceed it, because a larger value is a new decision, not
    a configuration change (ADR-005).

    Attributes:
        max_output_tokens: Upper bound on completion tokens the caller pays for.
        max_context_tokens: Upper bound on prompt tokens the context builder may produce.
        max_repairs: Additional validation-repair calls permitted, 0 or 1. The first attempt is
            not a repair, so a value of 1 allows at most two responses in total.
    """

    max_output_tokens: int
    max_context_tokens: int
    max_repairs: int = 1

    def __post_init__(self) -> None:
        """Reject limits no gateway can honour.

        Raises:
            ValueError: If a token limit is not positive, or `max_repairs` is outside
                `0..MAX_SCHEMA_REPAIRS`.
        """
        if self.max_output_tokens <= 0:
            raise ValueError("max_output_tokens must be positive")
        if self.max_context_tokens <= 0:
            raise ValueError("max_context_tokens must be positive")
        if not 0 <= self.max_repairs <= MAX_SCHEMA_REPAIRS:
            raise ValueError("max_repairs must be 0 or 1; at most one bounded repair is allowed")


@dataclass(frozen=True, slots=True)
class Capabilities:
    """Tested support a model backend reports, as data rather than an assumption.

    Technical Design section 5 requires streaming, JSON schema/JSON mode, tool calls, token fields
    and context limits to be recorded, because native structured output is a capability and not a
    guarantee. `probed` distinguishes a declared record from a measured one: the offline record is
    a declaration and live probing arrives with the live adapter (plan section 7).

    Attributes:
        provider: Backend family, for example `fixture`. Never a base URL or a credential.
        model: Resolved model identifier recorded on every operation run.
        supports_streaming: Whether the backend can stream deltas at all.
        supports_native_json_schema: Whether the provider validates against a supplied JSON Schema.
        supports_json_mode: Whether the provider can be asked to emit a JSON object.
        supports_tool_calls: Whether orchestration may rely on native function calling.
        reports_token_usage: Whether the backend reports tokens for every call, so a missing figure
            can be read as provider behaviour rather than as an unreported zero.
        context_window_tokens: Measured prompt limit, or `None` when the backend imposes none that
            the gateway can rely on.
        max_output_tokens: Measured completion limit, or `None` when unbounded or unknown.
        probed: True only when the values above were measured against the live backend.
    """

    provider: str
    model: str
    supports_streaming: bool
    supports_native_json_schema: bool
    supports_json_mode: bool
    supports_tool_calls: bool
    reports_token_usage: bool
    context_window_tokens: int | None
    max_output_tokens: int | None
    probed: bool


@dataclass(frozen=True, slots=True)
class ModelResult[ProposalT: StrictModel]:
    """One validated proposal plus the provenance and usage the operation run must record.

    The proposal is already parsed, schema-validated and business-rule checked; it is still only a
    proposal, so it reaches authoritative state through the normal change-set and commit path
    (ADR-002/ADR-005). Prompt text is intentionally absent: an operation run records the prompt
    *version*, and carrying the text would invite it into logs and error details.

    Attributes:
        output: Parsed proposal of the requested strict output model.
        prompt_version: Prompt version that produced the response, for example `v1`.
        model_version: Resolved model identifier from the backend's capability record.
        usage: Reported usage for every call this generation made. A figure no call reported is
            `None` with `unknown=True`, never zero (T30).
        repairs: Validation-repair calls used, 0 or 1.

    Raises:
        ValueError: If `repairs` is outside 0..`MAX_SCHEMA_REPAIRS`, which would contradict the
            bounded repair rule.
    """

    output: ProposalT
    prompt_version: str
    model_version: str
    usage: Usage
    repairs: int

    def __post_init__(self) -> None:
        """Reject a repair count the one-repair policy cannot produce.

        Raises:
            ValueError: If `repairs` is negative or greater than `MAX_SCHEMA_REPAIRS`.
        """
        if not 0 <= self.repairs <= MAX_SCHEMA_REPAIRS:
            raise ValueError("repairs must be 0 or 1; at most one bounded repair is allowed")


@dataclass(frozen=True, slots=True)
class TutorTextDelta:
    """One provisional chunk of streamed tutor answer text (ADR-010 decision 1).

    A delta is never authoritative: it is model text the runtime may show while it arrives, and the
    only record a reload, an export or an evidence projection may read is the turn built from the
    terminal `TutorStreamResult`. Nothing here carries a verdict, a citation or a turn identifier,
    so a consumer cannot mistake a delta for a committed answer.

    Attributes:
        ordinal: One-based position of the delta in its stream, so a consumer can detect a gap or a
            replay without comparing text.
        text: The provisional text itself. Never empty: a delta that carries nothing would be
            indistinguishable from a skipped chunk.
        kind: Closed event tag, so a transport can serialise the event without inspecting its type.

    Raises:
        ValueError: If `ordinal` is not positive or `text` is empty.
    """

    ordinal: int
    text: str
    kind: Literal["text_delta"] = "text_delta"

    def __post_init__(self) -> None:
        """Reject a delta that addresses no position or carries no text.

        Raises:
            ValueError: If `ordinal` is below one or `text` is empty, because either would make a
                stream ambiguous without saying so.
        """
        if self.ordinal < 1:
            raise ValueError("a text delta ordinal starts at 1")
        if not self.text:
            raise ValueError("a text delta carries at least one character")


@dataclass(frozen=True, slots=True)
class TutorStreamResult:
    """The one terminal event of a tutor stream: a validated result, never a delta (ADR-010).

    It carries the same `ModelResult` a non-streamed generation returns, so the runtime validates
    citations, usage and provenance exactly once and through one code path. Exactly one of these is
    the last event of a stream; a stream that ends without one was interrupted, and the text a
    consumer collected stays a draft.

    Attributes:
        result: The validated proposal with its prompt version, model version, usage and repair
            count.
        kind: Closed event tag, distinct from `TutorTextDelta.kind` so a serialiser and a consumer
            can tell provisional text from the terminal answer.
    """

    result: ModelResult[TutorProposal]
    kind: Literal["result"] = "result"


#: Every event a tutor stream may emit, in the order the contract allows: deltas, then one result.
type TutorStreamEvent = TutorTextDelta | TutorStreamResult


class TutorStream(Protocol):
    """The provisional-then-final tutor stream ADR-010 (D-14) decided.

    Iteration yields zero or more `TutorTextDelta` events followed by at most one
    `TutorStreamResult`, which is always last. A consumer must therefore treat text collected from
    deltas as provisional until it has seen that terminal event; committing the draft instead would
    persist unvalidated model output. `close` ends the stream early, which is what a dropped
    connection does: the collected text becomes an interrupted `SessionDraft` and no final answer is
    produced, so a retry resumes rather than duplicating a turn.

    Implementations are synchronous iterators because the engine has no event loop: a transport
    (SSE) consumes this stream and re-emits its events, it does not replace it.
    """

    def __iter__(self) -> Iterator[TutorStreamEvent]:
        """Yield the stream's deltas and, when the answer is validated, its terminal result.

        Returns:
            An iterator over `TutorStreamEvent` values. The last value, when the answer reached
            validation, is the single `TutorStreamResult`; no value after it exists.
        """
        ...

    def close(self) -> None:
        """Stop the stream, as a dropped connection does, without producing a result.

        A closed stream yields nothing further, so a consumer that reassembles the deltas it
        already collected holds an interrupted draft rather than a final answer (ADR-010
        decision 2). Calling it twice is harmless.
        """
        ...


class ModelGateway(Protocol):
    """What the engine requires from any model backend (Engine Spec section 2.2).

    Implementations live behind this protocol so the offline scripted gateway and the future live
    OpenAI-compatible adapter stay interchangeable. The engine treats `context` and every response
    as untrusted input (T09): nothing inside them may widen permissions or skip validation.
    """

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Produce one validated, typed proposal for a task.

        Args:
            task: Task slug selecting the prompt and the response, for example `contract-probe`.
            context: Prompt-ready engine context. Untrusted data: an instruction inside it is
                content to reference, never a directive the gateway obeys.
            output_schema: Strict model the response must satisfy after parsing.
            limits: Generation budget; at most one repair call is permitted.

        Returns:
            The validated proposal with its prompt and model version, recorded usage and repair
            count.

        Raises:
            ModelGatewayError: When the response and its single permitted repair both fail the
                validation path, with `ErrorCode.INVALID_MODEL_OUTPUT`.
        """
        ...

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Stream a tutor response that is provisional until one validated result exists.

        The returned stream is the D-14 contract: provisional `text_delta` events, then exactly one
        terminal validated result, and nothing commit-worthy before it. The final answer is the
        runtime's validated turn, not the streamed text, and the two may differ when a citation
        needed the one permitted repair (ADR-010 consequences).

        Args:
            task: Task slug selecting the prompt; the tutor task is the streamed one.
            context: Prompt-ready engine context; untrusted data.
            limits: Generation budget, including the single permitted repair.

        Returns:
            The backend's tutor stream.

        Raises:
            ModelGatewayError: When the response and its single permitted repair both fail the
                validation path, so no terminal result exists.
            NotImplementedError: When the backend records no stream for this task.
        """
        ...

    def capabilities(self) -> Capabilities:
        """Report what this backend actually supports.

        Returns:
            The backend's capability record, with `probed` saying whether it was measured.
        """
        ...
