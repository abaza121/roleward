"""The bounded extraction runner: one pinned request, one typed proposal, one traceable run.

What this module owns
---------------------
Engine Spec section 4.2 gives the analyst operations (`analyse_job`, `analyse_candidate`) one job:
turn one authorised snapshot into reviewable, source-backed proposals. The two operations differ
only in their versioned prompt, their strict output model and their semantic rules, so the seam they
share lives here: `ExtractionRunner.extract` runs a pinned request through the `ModelGateway` port,
verifies the returned proposal against the exact text that was pinned, enforces the Engine Spec
section 4.4 ceilings and records the attempt's provenance. This card exposes that typed callable
only; registering the operations on the facade is `I1.25`, and the analyst prompts and their assets
belong to `I1.11`, `I1.12` and `I1.15`.

Pinned inputs
-------------
An attempt reads nothing. Its inputs are `CapturedSource` values the caller already obtained through
the scope-filtered read (`SourceIngestionService.read_source`), so each one is the exact stored text
of one snapshot version, re-proven against its recorded hash before it arrived here. The runner
projects them onto `InputPin` — the snapshot identifier and version pair an operation run records —
and refuses two versions of the same snapshot, because a span that names that identifier could no
longer be attributed to one text.

Strict payload and span integrity
---------------------------------
The output model is a `StrictModel`, so an unknown field, a missing field or a value of the wrong
type fails before the runner sees the proposal. Everything the model returns is still untrusted
(T09), so the runner then applies the one check a schema cannot express: every span the proposal
claims must quote the pinned text. `ExtractionTask.span_extractor` states which fields of a
proposal are spans, and each is verified with `CapturedSource.verify_span`, which proves half-open
code-point offsets, the same snapshot version and excerpt equality. A span from another snapshot,
an offset range outside the text or a re-typed excerpt is refused; no offset is clamped, no excerpt
is repaired and no text is echoed into the failure.

Repair and retry
----------------
ADR-005 and Engine Spec section 4.4 allow one repair of a response that fails validation, and two
transient retries of a call that never produced one. The two are different and are counted
differently:

* The gateway owns the repair of a response it rejects (`json_syntax`, `schema`, `business_rule`),
  which is why the attempt asks for `max_repairs=1` and records the repair count the gateway
  reports.
* A span refusal is decided here, after a schema-valid proposal, so the runner spends the same
  single repair itself: it re-asks the pinned request with `max_repairs=0` and accepts the second
  proposal only if it verifies. A second refusal ends the attempt. A repair is never attempted when
  the gateway already used its one, so one attempt can consult at most two proposals. The repair
  re-asks the same pinned request: a textual "fix your spans" instruction would be an unversioned
  prompt change, and ADR-005 keeps instructions in the versioned prompt asset.
* A transient transport failure is a call that produced no proposal at all, so up to two retries are
  allowed; an authorisation or deterministic policy failure is never repaired or retried, and a
  `MissingFixtureError` is a fixture defect that propagates untouched.

Limits
------
`ExtractionLimits` can only express the Engine Spec section 4.4 ceilings — 8,000 context and 2,000
output tokens per call, twelve model calls, one repair and two transient retries — and refuses a
larger request instead of clamping it, because a bigger number is a new decision rather than a
setting. A model that reports a smaller context window than the request needs is answered with a
recoverable `BUDGET_EXCEEDED` failure naming the window: the caller is asked to reduce the input,
never given a silently truncated one. The whole attempt's worst case is reserved before the first
call, so no run can pass the call ceiling by a repair or a retry nobody counted.

Run provenance and honest usage
-------------------------------
One attempt records one run, whichever way it ends: the operation, the resolved model, the prompt
version, the output schema name and version, the analysis policy version, the exact input snapshot
versions, the repair count, the provider-reported usage and the failure code. Usage is never
invented: a call that reported nothing, and a transient failure that may already have cost money,
leave the figures unset with `unknown=True` rather than zero (T30).

Failure is safe
---------------
A failed attempt records a failed run and no analysis, so no partial findings reach authoritative
state and a retry resumes from the pinned input instead of reshaping what is already stored
(Engine Spec section 4.4). Failure text names the task, the output schema and a closed reason, never
the prompt, the context, an excerpt or the model's own text (D-06, T09).

Transaction boundary
--------------------
The runner opens neither a connection nor a transaction. It reads the clock once, makes its calls,
then hands one prepared request to the injected `ExtractionCommitter`, whose SQLite implementation
commits the run and the analysis atomically. No write transaction can therefore span a model call,
and refusing a request — an unusable limit, a call budget that cannot fit, a capability mismatch —
happens before any call and writes nothing at all.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from types import MappingProxyType
from typing import Final, Literal, NoReturn, Protocol

from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.ids import RunId, SourceId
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
)
from roleward.engine.runtime.errors import (
    BudgetFailure,
    ProviderFailure,
    RolewardError,
    ValidationFailure,
)
from roleward.engine.runtime.ingestion import mint_run_id, utc_now
from roleward.engine.runtime.input_text import CapturedSource, SpanProposal

#: Status of one recorded attempt. It mirrors `operation_runs.status`, so the commit path stores the
#: value it reads rather than mapping an engine vocabulary onto a storage vocabulary.
type ExtractionStatus = Literal["complete", "failed"]

#: Function naming the span proposals one validated proposal carries, for the task that owns it.
#:
#: The descriptor supplies it rather than the runner inferring it, so a task cannot gain or lose
#: citation checking by accident: a task whose output quotes nothing states `None` explicitly.
type SpanExtractor[ProposalT: StrictModel] = Callable[[ProposalT], tuple[SpanProposal, ...]]

#: Closed reason a span audit fails, used in safe failure text and never in stored content.
#:
#: The three members are the three ways a proposal can misquote its source: another snapshot's
#: offset range, a range that is not inside the pinned text (including a reversed or non-integer
#: one), and an excerpt that is not the exact slice at its own offsets.
type SpanReason = Literal["foreign_snapshot", "unverified_span", "mismatched_span"]

#: Safe sentences one span reason carries. Each is closed vocabulary plus field names, so a failure
#: can explain the rule without quoting an offset, an excerpt or the model's text.
SPAN_REASON_TEXT: Final[Mapping[SpanReason, str]] = MappingProxyType(
    {
        "foreign_snapshot": "a span names a snapshot that is not one of the pinned inputs",
        "unverified_span": "a span is not a half-open range inside the pinned text",
        "mismatched_span": "a span excerpt is not the exact pinned slice at its offsets",
    }
)

#: Maps the `field` detail a `verify_span` refusal carries onto the closed span reason.
#:
#: `verify_span` already distinguishes the three rules, and its `field` detail is on the D-06
#: allowlist, so the audit reads the rule from there instead of matching on message text.
_SPAN_REASON_BY_FIELD: Final[Mapping[str, SpanReason]] = MappingProxyType(
    {
        "snapshot_id": "foreign_snapshot",
        "span": "unverified_span",
        "excerpt": "mismatched_span",
    }
)

#: Fallback reason for a span refusal this module did not anticipate, for example a stored capture
#: whose own text is no longer storable. It stays closed on purpose: an unexpected `field` must not
#: become free-form failure text.
UNEXPECTED_SPAN_REASON: Final[SpanReason] = "unverified_span"

#: Grammar of the registered operation name a task belongs to, for example `analyse_job`.
#:
#: It is the registry's own identifier shape (`operation_registry.OPERATION_NAME_PATTERN`) restated
#: as a plain pattern because the registry module imports the facade, and a runtime module that
#: only needs the shape must not drag the catalogue in.
OPERATION_NAME_PATTERN: Final[str] = r"^[a-z][a-z0-9_]{0,63}$"

#: Grammar of a named output schema, because the run row records the class name a fixed document
#: was validated against and a name that is not an identifier could not identify one.
OUTPUT_SCHEMA_NAME_PATTERN: Final[str] = r"^[A-Za-z_][A-Za-z0-9_]*$"

#: Safe text a refusal of unusable pinned inputs carries. The failing field travels in `details`.
INVALID_INPUTS_MESSAGE: Final[str] = (
    "The extraction attempt needs pinned inputs the snapshot store can identify."
)

#: Safe text an idempotency key a run row could not carry produces.
INVALID_KEY_MESSAGE: Final[str] = (
    "The extraction attempt needs a non-empty idempotency key with no surrounding whitespace; the "
    "operation run stores it as supplied."
)


@dataclass(frozen=True, slots=True)
class InputPin:
    """One input record version an extraction attempt read, as the run row records it.

    It is a projection of `CapturedSource` rather than the capture itself, on purpose: a run row
    stores the snapshot identifier and version it consumed, and handing the commit path the text as
    well would invite private source content into a provenance row. The pair is exact, so a later
    reader can re-open the same snapshot version and reproduce the spans the proposal quoted.

    Attributes:
        source_id: Application-issued `source:<uuid7>` identifier of the pinned snapshot.
        version: Snapshot version the attempt consumed; a captured source has exactly one.
    """

    source_id: SourceId
    version: int


@dataclass(frozen=True, slots=True)
class ExtractionTask[ProposalT: StrictModel]:
    """One pinned extraction contract: which task, which prompt tree, which typed proposal.

    The descriptor carries everything that must stay fixed for a result to be reproducible, and it
    is built by the analyst operation that owns the prompt (I1.11, I1.12), not guessed here. The
    operation name is separate from the task slug because a task is a prompt-tree directory
    (`analyse-job`) while an operation is the registered facade name (`analyse_job`); the run row
    records both.

    Attributes:
        operation: Registered operation name the attempt belongs to, for example `analyse_job`.
        name: Task slug the gateway resolves the prompt and the response with, for example
            `analyse-job`; it follows the prompt tree's directory grammar.
        proposal_model: Strict output model the response must satisfy.
        output_schema_name: Name of the versioned output document, recorded on every run so a
            stored proposal can be re-validated later.
        output_schema_version: Version of that document; independent of the wire contract version.
        policy_version: Version of the analysis policy the attempt applied (plan section 5).
        span_extractor: Function naming the span proposals a validated proposal carries, or `None`
            for a task whose output quotes nothing. It is supplied by the owning contract instead of
            being inferred here, so a task cannot gain or lose citation checking by accident.
    """

    operation: str
    name: str
    proposal_model: type[ProposalT]
    output_schema_name: str
    output_schema_version: int
    policy_version: str
    span_extractor: SpanExtractor[ProposalT] | None = None

    def __post_init__(self) -> None:
        """Refuse a descriptor whose identifiers could not be recorded or resolved.

        Raises:
            ValueError: If the operation name, task slug, output schema name or policy version does
                not have its documented shape, or the schema version is not positive. Every case is
                a composition defect rather than a learner-facing outcome, so it is a `ValueError`
                and never a D-06 failure.
        """
        for field_name, value, pattern in (
            ("operation", self.operation, OPERATION_NAME_PATTERN),
            ("name", self.name, TASK_SLUG_PATTERN),
            ("output_schema_name", self.output_schema_name, OUTPUT_SCHEMA_NAME_PATTERN),
        ):
            if re.fullmatch(pattern, value) is None:
                raise ValueError(f"{field_name} {value!r} must match {pattern}")
        if not self.policy_version or self.policy_version != self.policy_version.strip():
            raise ValueError(
                "policy_version must be a non-empty version string with no surrounding whitespace"
            )
        if self.output_schema_version < 1:
            raise ValueError("output_schema_version must be a positive document version")


@dataclass(frozen=True, slots=True)
class ExtractionLimits:
    """The Engine Spec section 4.4 budget one extraction attempt may spend.

    Every default is the documented ceiling, so an attempt that states no budget asks for exactly
    what the specification allows and nothing more. A larger value is refused rather than clamped:
    widening a limit is a recorded decision, not a caller's configuration choice. The two token
    figures bound one call, while `max_calls`, `max_repairs` and `max_transient_retries` bound the
    whole attempt and are what keeps a pathological validation loop inside the run ceiling.

    Attributes:
        max_context_tokens: Prompt tokens one call may spend; at most
            `MAX_EXTRACTION_CONTEXT_TOKENS`.
        max_output_tokens: Completion tokens one call may produce; at most
            `MAX_EXTRACTION_OUTPUT_TOKENS`.
        max_repairs: Repair calls one attempt may make, 0 or 1.
        max_calls: Model calls the whole attempt may make; at most `MAX_ANALYSIS_CALLS`.
        max_transient_retries: Retries of a call that failed transiently; at most
            `MAX_TRANSIENT_RETRIES`.
    """

    max_context_tokens: int = MAX_EXTRACTION_CONTEXT_TOKENS
    max_output_tokens: int = MAX_EXTRACTION_OUTPUT_TOKENS
    max_repairs: int = MAX_SCHEMA_REPAIRS
    max_calls: int = MAX_ANALYSIS_CALLS
    max_transient_retries: int = MAX_TRANSIENT_RETRIES

    def __post_init__(self) -> None:
        """Refuse a budget above the documented ceiling or below one usable call.

        Raises:
            ValueError: If a token limit or the call ceiling is not between one and its documented
                maximum, if `max_repairs` is outside 0..1, or if `max_transient_retries` is outside
                0..2. Each case is a configuration defect, not a learner-facing outcome.
        """
        for field_name, value, ceiling in (
            ("max_context_tokens", self.max_context_tokens, MAX_EXTRACTION_CONTEXT_TOKENS),
            ("max_output_tokens", self.max_output_tokens, MAX_EXTRACTION_OUTPUT_TOKENS),
            ("max_calls", self.max_calls, MAX_ANALYSIS_CALLS),
        ):
            if not 1 <= value <= ceiling:
                raise ValueError(
                    f"{field_name} must be between 1 and {ceiling}; a wider limit is a new "
                    "decision rather than a configuration change"
                )
        if not 0 <= self.max_repairs <= MAX_SCHEMA_REPAIRS:
            raise ValueError(
                f"max_repairs must be between 0 and {MAX_SCHEMA_REPAIRS}; at most one bounded "
                "repair is allowed"
            )
        if not 0 <= self.max_transient_retries <= MAX_TRANSIENT_RETRIES:
            raise ValueError(
                f"max_transient_retries must be between 0 and {MAX_TRANSIENT_RETRIES}; a further "
                "retry is a new decision"
            )


#: Budget an attempt spends when the caller states none: exactly the documented ceilings.
#:
#: It is a module constant rather than a default argument expression because the value is immutable
#: and shared, so no call has to build one and no caller can mutate another's budget.
DEFAULT_EXTRACTION_LIMITS: Final[ExtractionLimits] = ExtractionLimits()


@dataclass(frozen=True, slots=True)
class ExtractionRun:
    """One attempt's provenance, mirroring the `operation_runs` row an adapter will write.

    The record holds identifiers, versions, counts and reported usage only. It carries no prompt,
    context, excerpt or model text, which is what makes a failed run safe to store and to log: the
    row explains which task, prompt, schema, policy, model and inputs an attempt used and how it
    ended, never what content it read or proposed.

    Attributes:
        run_id: `run:<uuid7>` identifier minted for this attempt.
        operation: Registered operation name the attempt belongs to.
        idempotency_key: Caller-supplied replay key, unique per owner and operation.
        status: `complete` when the attempt stored an analysis, `failed` when it stored none.
        inputs: Exact input record versions the attempt consumed, in the caller's pinned order.
        prompt_version: Prompt version the gateway resolved, or `None` when no response was
            accepted and the gateway reported none.
        model: Resolved model identifier the gateway reported, or `None` when it reported none.
        policy_version: Version of the analysis policy the attempt applied.
        output_schema_name: Name of the versioned document the accepted proposal satisfied, or
            `None` for a failed attempt, which stored no document.
        output_schema_version: Version of that document, or `None`; it is stated together with the
            name or not at all.
        usage: Provider-reported usage, with `unknown=True` when any figure was not reported. It is
            never a zero substitute (T30).
        repairs: Repair calls the attempt used, or `None` when the failure gave no count.
        error_code: Closed error code a failed attempt ended with, or `None` when it committed.
        started_at: When the attempt started, timezone-aware.
        finished_at: When the attempt produced this record, timezone-aware.
        duration_ms: Elapsed milliseconds the caller measured, never negative.
    """

    run_id: RunId
    operation: str
    idempotency_key: str
    status: ExtractionStatus
    inputs: tuple[InputPin, ...]
    prompt_version: str | None
    model: str | None
    policy_version: str
    output_schema_name: str | None
    output_schema_version: int | None
    usage: Usage
    repairs: int | None
    error_code: ErrorCode | None
    started_at: datetime
    finished_at: datetime
    duration_ms: int

    def __post_init__(self) -> None:
        """Prove the row states its output schema both-or-neither and a duration it can store.

        Raises:
            ValueError: If exactly one of the output schema's name and version is set, a failure
                code and a status disagree, or a datetime is naive. Those combinations would store
                a row claiming validation or a completion that did not happen.
        """
        if (self.output_schema_name is None) != (self.output_schema_version is None):
            raise ValueError(
                "output_schema_name and output_schema_version state the validated document "
                "together or not at all"
            )
        if (self.status == "failed") != (self.error_code is not None):
            raise ValueError("a failed run states its error code, and a complete run states none")
        if self.started_at.utcoffset() is None or self.finished_at.utcoffset() is None:
            raise ValueError("an operation run records timezone-aware instants")
        if self.duration_ms < 0:
            raise ValueError("an operation run records a non-negative duration")


@dataclass(frozen=True, slots=True)
class ExtractionCommitRequest:
    """Everything one attempt's commit writes, prepared before the transaction opens.

    A plain value: it holds the run row and the validated proposal (or `None` for a failed attempt),
    never a connection, a clock or a callback. That is what lets the model calls, the span audit and
    every timestamp happen before the commit path opens a write transaction.

    Attributes:
        run: Provenance of the attempt, recorded either way.
        analysis: The validated proposal to store on success, or `None` on failure. A failed attempt
            stores its run without an analysis, so no partial findings become authoritative.
        derived_records: Records the operation derived from this validated proposal, written in the
            same transaction as the run row and the analysis. They are already minted contract
            models with application-issued identifiers, so the commit path never names one; an
            identical version already stored is reused, and a failed attempt carries none.
    """

    run: ExtractionRun
    analysis: StrictModel | None
    derived_records: tuple[StrictModel, ...] = ()


class ExtractionCommitter(Protocol):
    """The atomic run-and-analysis commit boundary an extraction attempt needs.

    It is one method, and its SQLite implementation (I1.17) writes the `operation_runs` row and the
    analysis record in one short transaction, applying the caller's `Scope` inside every statement.
    The protocol lives here rather than in `ports/store.py` because the store port is the generic
    record surface and this write is specific to one operation's provenance; `store.py` is unchanged
    by this card.
    """

    def commit_extraction(self, scope: Scope, request: ExtractionCommitRequest) -> None:
        """Persist one attempt: its run row, and the analysis when there is one.

        Args:
            scope: Owner and optional journey the attempt belongs to, derived by the runtime from
                the authenticated principal. The implementation filters every write on it, so a
                foreign scope writes nothing and raises the same failure a read would (D-06).
            request: The prepared run row and the validated proposal, or `None` for a failed
                attempt.

        Raises:
            RolewardError: Any typed failure the commit path raises, for example `NotFoundFailure`
                for a foreign scope or `ConflictFailure` for a replay that disagrees with the stored
                one. A commit failure leaves the previous state readable.
        """
        ...


@dataclass(frozen=True, slots=True)
class ExtractionResult[ProposalT: StrictModel]:
    """One successful extraction attempt: the validated proposal and its provenance.

    The proposal is already schema-valid and span-verified, but it is still only a proposal: it
    reached authoritative state through the commit path, and it never became authoritative here
    (ADR-002, ADR-005).

    Attributes:
        run_id: Run identifier of the attempt that committed the analysis.
        operation: Registered operation name the attempt belongs to.
        task: Task slug the gateway resolved.
        proposal: The validated, span-verified proposal to hand to the operation's result model.
        prompt_version: Prompt version that produced the accepted response.
        model_version: Resolved model identifier the gateway reported.
        output_schema_name: Name of the versioned output document the proposal satisfies.
        output_schema_version: Version of that document.
        policy_version: Version of the analysis policy the attempt applied.
        inputs: Exact input record versions the attempt consumed.
        usage: Usage across every call the attempt made; unknown figures stay `None`.
        repairs: Repair calls the attempt used, 0 or 1.
        duration_ms: Elapsed milliseconds the attempt measured, never negative.
    """

    run_id: RunId
    operation: str
    task: str
    proposal: ProposalT
    prompt_version: str
    model_version: str
    output_schema_name: str
    output_schema_version: int
    policy_version: str
    inputs: tuple[InputPin, ...]
    usage: Usage
    repairs: int
    duration_ms: int


@dataclass(slots=True)
class _Attempt[ProposalT: StrictModel]:
    """One attempt in flight: its fixed identity, its budget and the usage ledger so far.

    The values are settled before the first model call, so a failure at any point can describe
    itself without re-reading a clock, re-minting an identifier or guessing what was spent. The
    record is private and mutable on purpose — the usage ledger is written once per call — while
    every value it exposes to a run row is already validated.

    Attributes:
        scope: Authorisation scope the attempt commits under.
        task: Pinned extraction contract the attempt applies.
        inputs: Captured sources the attempt is pinned to; the only text a span may quote.
        pins: Input record versions the run row records.
        idempotency_key: Caller-supplied replay key.
        run_id: Run identifier minted for this attempt.
        started_at: Instant the attempt started at.
        limits: Attempt budget the caller stated.
        call_limits: Per-call budget the model window allows.
        reported: One usage record per call made, in call order.
    """

    scope: Scope
    task: ExtractionTask[ProposalT]
    inputs: Sequence[CapturedSource]
    pins: tuple[InputPin, ...]
    idempotency_key: str
    run_id: RunId
    started_at: datetime
    limits: ExtractionLimits
    call_limits: GenerationLimits
    reported: list[Usage] = field(default_factory=list[Usage])


class ExtractionRunner:
    """Run one pinned extraction attempt through a model gateway and record it.

    One instance holds no per-attempt state: the gateway, the committer, the identifier source and
    the clock are injected, so the same runner serves the application and a test with a fake
    gateway and a recording committer. It is safe to build per request.

    Attributes:
        _gateway: Model port the attempt calls; never a concrete adapter.
        _committer: Atomic run-and-analysis commit boundary.
        _new_run_id: Source of operation-run identifiers, called once per attempt.
        _clock: Source of every instant the attempt records, read before the commit.
    """

    def __init__(
        self,
        *,
        gateway: ModelGateway,
        committer: ExtractionCommitter,
        new_run_id: Callable[[], RunId] = mint_run_id,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        """Bind the runner to one model port, one commit boundary and its identifier and clock.

        Args:
            gateway: Model gateway the attempt generates through.
            committer: Commit boundary that stores the run and, on success, the analysis.
            new_run_id: Source of `run:<uuid7>` identifiers; the ingestion module's factory is the
                default so the engine has one way to mint a run identifier, not two.
            clock: Source of the current instant; the ingestion module's UTC clock is the default,
                so no module re-spells "now".
        """
        self._gateway = gateway
        self._committer = committer
        self._new_run_id = new_run_id
        self._clock = clock

    def extract[ProposalT: StrictModel](
        self,
        scope: Scope,
        task: ExtractionTask[ProposalT],
        *,
        inputs: Sequence[CapturedSource],
        context: str,
        idempotency_key: str,
        limits: ExtractionLimits = DEFAULT_EXTRACTION_LIMITS,
    ) -> ExtractionResult[ProposalT]:
        """Run one pinned attempt and return its validated proposal with its provenance.

        Args:
            scope: Owner and optional journey the attempt is authorised for; it is passed to the
                commit path and never derived from model output or from a pinned input.
            task: Pinned extraction contract: operation, task slug, output model and schema
                identity, policy version and span extractor.
            inputs: Captured sources the request is pinned to, already read through the scoped
                store. They are the only text a span may quote.
            context: Prompt-ready engine context. It is untrusted data (T09): it is passed to the
                gateway unchanged, is never logged here, and an instruction inside it cannot widen
                permissions, skip validation or change the repair policy.
            idempotency_key: Caller-supplied replay key, recorded on the run row.
            limits: Budget of the attempt; defaults to the documented Engine Spec section 4.4
                ceilings.

        Returns:
            The validated proposal with its run identifier, prompt and model version, output schema
            identity, policy version, pinned input versions, usage and repair count.

        Raises:
            BudgetFailure: `BUDGET_EXCEEDED` when the request needs more context than the model
                window, or when one attempt's worst case exceeds the call ceiling. The first case is
                retryable and names the window: reduce the input and retry, never truncate.
            ModelGatewayError: `INVALID_MODEL_OUTPUT` when the response and the single permitted
                repair both fail validation, or when a proposal misquotes its pinned source. The
                failed attempt has been recorded without an analysis.
            ProviderFailure: When the gateway failed and no retry was allowed or left. A transient
                failure is retried at most twice; an authorisation or policy failure is never
                retried and, because it is not model output, is not recorded as an attempt either.
            ValidationFailure: `INVALID_DOCUMENT` when the pinned inputs or the idempotency key are
                unusable, or when the gateway reports a prompt version that is not a version
                directory. Nothing is called for the first case and nothing is committed for either.
            RolewardError: Any other typed failure the commit path raises while recording the
                attempt.
            ValueError: If the clock returns a naive instant, or the gateway reports a model or
                prompt identifier no run row could attribute. Both are composition defects.
        """
        # Step 1: refuse a request that cannot fit, before any identifier is minted, any call is
        # made and any row could be written.
        started_at = self._clock()
        if started_at.utcoffset() is None:
            raise ValueError("the extraction clock must return a timezone-aware instant")
        pins = _pinned_inputs(inputs)
        key = _checked_key(idempotency_key)
        call_limits = _call_limits(limits, self._gateway.capabilities())
        _require_call_budget(limits)
        # Step 2: settle everything the attempt must state about itself, so any later failure can
        # describe itself without re-reading a clock or re-minting an identifier.
        attempt: _Attempt[ProposalT] = _Attempt(
            scope=scope,
            task=task,
            inputs=inputs,
            pins=pins,
            idempotency_key=key,
            run_id=self._new_run_id(),
            started_at=started_at,
            limits=limits,
            call_limits=call_limits,
        )
        # Step 3: one generate call (its own repair and transient retries included), then the span
        # audit and at most one semantic repair.
        return self._attempt(attempt, context)

    def _attempt[ProposalT: StrictModel](
        self, attempt: _Attempt[ProposalT], context: str
    ) -> ExtractionResult[ProposalT]:
        """Generate one proposal, audit its spans, and spend the attempt's single repair if needed.

        Args:
            attempt: The attempt's settled identity, budget and usage ledger.
            context: Prompt-ready context, passed through as untrusted data.

        Returns:
            The accepted proposal with its provenance, already committed.

        Raises:
            ModelGatewayError: `INVALID_MODEL_OUTPUT` when the first response and the permitted
                repair both fail, or when a response misquotes its pinned source and no repair is
                left to spend.
            ProviderFailure: The gateway's failure, after the failed attempt was recorded.
            RolewardError: Any typed failure the commit path raises.
        """
        try:
            first = self._generate(attempt, context)
        except ProviderFailure as error:
            self._refuse(
                attempt,
                error,
                repairs=_repairs_from_error(error),
                prompt_version=_prompt_version_from_error(error),
            )
        reason = _span_violation(attempt.task, attempt.inputs, first.output)
        if reason is None:
            return self._commit_analysis(attempt, first, repairs=first.repairs)
        # The gateway accepted the response, so its repair budget is unspent and the runner may
        # spend the one semantic repair on the same pinned request. A response the gateway already
        # repaired is the attempt's last word, so a second refusal ends it.
        if first.repairs > 0 or attempt.limits.max_repairs < MAX_SCHEMA_REPAIRS:
            self._refuse(
                attempt,
                _span_failure(
                    attempt.task,
                    first.prompt_version,
                    reason,
                    attempts=first.repairs + 1,
                ),
                repairs=first.repairs,
                prompt_version=first.prompt_version,
            )
        try:
            repaired = self._generate(
                attempt, context, call_limits=_without_repair(attempt.call_limits)
            )
        except ProviderFailure as error:
            self._refuse(
                attempt, error, repairs=MAX_SCHEMA_REPAIRS, prompt_version=first.prompt_version
            )
        second_reason = _span_violation(attempt.task, attempt.inputs, repaired.output)
        if second_reason is None:
            return self._commit_analysis(attempt, repaired, repairs=MAX_SCHEMA_REPAIRS)
        self._refuse(
            attempt,
            _span_failure(
                attempt.task,
                repaired.prompt_version,
                second_reason,
                attempts=MAX_SCHEMA_REPAIRS + 1,
            ),
            repairs=MAX_SCHEMA_REPAIRS,
            prompt_version=repaired.prompt_version,
        )

    def _generate[ProposalT: StrictModel](
        self,
        attempt: _Attempt[ProposalT],
        context: str,
        *,
        call_limits: GenerationLimits | None = None,
    ) -> ModelResult[ProposalT]:
        """Call the gateway once, retrying a transient transport failure up to the documented cap.

        A transient failure produced no proposal, so it is not a repair and costs one call: the
        attempt records unknown usage for it because a provider timeout may already have incurred
        cost (Engine Spec section 4.4). Any other gateway failure propagates unchanged, which is
        what keeps an authorisation or policy refusal from being retried.

        Args:
            attempt: The attempt whose task, ledger and budget the call uses.
            context: Prompt-ready context, passed through as untrusted data.
            call_limits: Per-call budget for this call, or `None` for the attempt's own.

        Returns:
            The gateway's validated result for the first call that produced a proposal.

        Raises:
            ProviderFailure: The final transient or non-transient gateway failure. The caller
                records the failed attempt and re-raises it.
        """
        budget = attempt.call_limits if call_limits is None else call_limits
        retries = 0
        while True:
            try:
                result = self._gateway.generate(
                    attempt.task.name, context, attempt.task.proposal_model, budget
                )
            except ProviderFailure as error:
                # The call happened, so its usage is unknown rather than absent; an unreported
                # figure enters the ledger as an unknown record, never as a zero.
                attempt.reported.append(Usage(unknown=True))
                if not error.retryable or retries >= attempt.limits.max_transient_retries:
                    raise
                retries += 1
                continue
            attempt.reported.append(result.usage)
            return result

    def _refuse[ProposalT: StrictModel](
        self,
        attempt: _Attempt[ProposalT],
        error: RolewardError,
        *,
        repairs: int | None,
        prompt_version: str | None,
    ) -> NoReturn:
        """Record the failed attempt, then raise the failure that ended it.

        Args:
            attempt: The attempt being recorded; its pinned input versions are stored either way so
                a retry resumes from the same snapshot versions.
            error: The typed failure the attempt ended with.
            repairs: Repair calls used, or `None` when the failure reported no count.
            prompt_version: Resolved prompt version, or `None` when the gateway reported none.

        Raises:
            RolewardError: `error` itself, after the run row is stored without an analysis. A commit
                failure is raised from `error`, so neither outcome is hidden.
        """
        try:
            self._record_failed_run(
                attempt, repairs=repairs, prompt_version=prompt_version, error=error
            )
        except RolewardError as commit_error:
            # The failure that ended the attempt stays the visible outcome; the commit failure is
            # attached as its cause so a scope or conflict problem is still diagnosable.
            raise error from commit_error
        raise error

    def _commit_analysis[ProposalT: StrictModel](
        self,
        attempt: _Attempt[ProposalT],
        accepted: ModelResult[ProposalT],
        *,
        repairs: int,
    ) -> ExtractionResult[ProposalT]:
        """Record a complete run beside its analysis, then return the provenance and proposal.

        Args:
            attempt: The attempt's settled identity, pins and usage ledger.
            accepted: The accepted model result, with its prompt and model version.
            repairs: Repair calls the attempt used, 0 or 1.

        Returns:
            The result carrying the validated proposal and its provenance.

        Raises:
            ValidationFailure: `INVALID_DOCUMENT` when the gateway reports a prompt version that is
                not a version directory, which would make the run row unattributable.
            RolewardError: Any typed failure the commit path raises.
            ValueError: If the gateway reports a model identifier no run row could attribute.
        """
        prompt_version = _checked_prompt_version(accepted.prompt_version)
        model = _checked_model_version(accepted.model_version)
        finished_at = self._clock()
        run = ExtractionRun(
            run_id=attempt.run_id,
            operation=attempt.task.operation,
            idempotency_key=attempt.idempotency_key,
            status="complete",
            inputs=attempt.pins,
            prompt_version=prompt_version,
            model=model,
            policy_version=attempt.task.policy_version,
            output_schema_name=attempt.task.output_schema_name,
            output_schema_version=attempt.task.output_schema_version,
            usage=_aggregated_usage(attempt.reported),
            repairs=repairs,
            error_code=None,
            started_at=attempt.started_at,
            finished_at=finished_at,
            duration_ms=_elapsed_ms(attempt.started_at, finished_at),
        )
        self._committer.commit_extraction(
            attempt.scope, ExtractionCommitRequest(run=run, analysis=accepted.output)
        )
        return ExtractionResult(
            run_id=attempt.run_id,
            operation=attempt.task.operation,
            task=attempt.task.name,
            proposal=accepted.output,
            prompt_version=prompt_version,
            model_version=model,
            output_schema_name=attempt.task.output_schema_name,
            output_schema_version=attempt.task.output_schema_version,
            policy_version=attempt.task.policy_version,
            inputs=attempt.pins,
            usage=run.usage,
            repairs=repairs,
            duration_ms=run.duration_ms,
        )

    def _record_failed_run[ProposalT: StrictModel](
        self,
        attempt: _Attempt[ProposalT],
        *,
        repairs: int | None,
        prompt_version: str | None,
        error: RolewardError,
    ) -> None:
        """Store the failed attempt and no analysis, so nothing partial becomes authoritative.

        Args:
            attempt: The attempt's settled identity, pins and usage ledger.
            repairs: Repair calls used, or `None` when the failure reported no count.
            prompt_version: Resolved prompt version, or `None` when the gateway reported none.
            error: The typed failure the attempt ended with; only its closed code is stored.

        Raises:
            RolewardError: Any typed failure the commit path raises.
            ValueError: If the clock returns a naive instant.
        """
        finished_at = self._clock()
        run = ExtractionRun(
            run_id=attempt.run_id,
            operation=attempt.task.operation,
            idempotency_key=attempt.idempotency_key,
            status="failed",
            inputs=attempt.pins,
            prompt_version=prompt_version,
            model=None,
            policy_version=attempt.task.policy_version,
            output_schema_name=None,
            output_schema_version=None,
            usage=_aggregated_usage(attempt.reported),
            repairs=repairs,
            error_code=error.code,
            started_at=attempt.started_at,
            finished_at=finished_at,
            duration_ms=_elapsed_ms(attempt.started_at, finished_at),
        )
        self._committer.commit_extraction(
            attempt.scope, ExtractionCommitRequest(run=run, analysis=None)
        )


def _span_violation[ProposalT: StrictModel](
    task: ExtractionTask[ProposalT],
    inputs: Sequence[CapturedSource],
    proposal: ProposalT,
) -> SpanReason | None:
    """Return the first way one proposal misquotes its pinned source, or `None` when it quotes it.

    Every span is proved against the capture it names, never against a caller-supplied document and
    never against the proposal's own excerpt: `verify_span` compares the excerpt with the exact
    half-open slice of the pinned text, so a re-typed passage, a range outside the text, a boolean
    offset or another snapshot's range cannot pass.

    Args:
        task: Pinned extraction contract, whose extractor names the proposal's spans.
        inputs: Captured sources the attempt is pinned to.
        proposal: Schema-valid proposal the model returned.

    Returns:
        The closed reason of the first refused span, or `None` when every span verified.
    """
    if task.span_extractor is None:
        return None
    captures: Mapping[str, CapturedSource] = {capture.source_id: capture for capture in inputs}
    for proposed in task.span_extractor(proposal):
        capture = captures.get(proposed.snapshot_id)
        # A span may only quote a text this attempt pinned, so an unknown identifier is refused
        # before any offset of it is trusted.
        if capture is None:
            return "foreign_snapshot"
        try:
            capture.verify_span(proposed)
        except ValidationFailure as refusal:
            field_name = refusal.details.get("field")
            if isinstance(field_name, str):
                return _SPAN_REASON_BY_FIELD.get(field_name, UNEXPECTED_SPAN_REASON)
            return UNEXPECTED_SPAN_REASON
    return None


def _span_failure[ProposalT: StrictModel](
    task: ExtractionTask[ProposalT],
    prompt_version: str | None,
    reason: SpanReason,
    *,
    attempts: int,
) -> ModelGatewayError:
    """Build the safe `INVALID_MODEL_OUTPUT` failure for a proposal that misquotes its source.

    Args:
        task: Pinned extraction contract the proposal was generated for.
        prompt_version: Prompt version that produced the refused proposal, or `None` when unknown.
        reason: Closed reason the span audit refused the proposal.
        attempts: Responses the attempt consulted, which is also the repair count plus one.

    Returns:
        The gateway failure the attempt ends with, carrying only identifiers, the failure kind and
        a count. `failure_kind` is `business_rule`: the response satisfied its schema and a semantic
        rule rejected it.
    """
    details: dict[str, str | int] = {
        "task": task.name,
        "output_schema": task.output_schema_name,
        "attempts": attempts,
        "failure_kind": "business_rule",
    }
    if prompt_version is not None:
        details["prompt_version"] = prompt_version
    return ModelGatewayError(
        ErrorCode.INVALID_MODEL_OUTPUT,
        f"the proposal for task {task.name!r} did not satisfy {task.output_schema_name!r} after "
        f"{attempts} attempt(s): {SPAN_REASON_TEXT[reason]}",
        details=details,
    )


def _call_limits(limits: ExtractionLimits, capabilities: Capabilities) -> GenerationLimits:
    """Turn one attempt budget into the per-call budget, or ask for a smaller input.

    The request's context budget must fit the window the backend reports. A backend that can only
    accept less is answered with a recoverable failure naming the window instead of a clamped
    request: silently shrinking the prompt would drop explicit requirements, which Engine Spec
    section 4.4 forbids. Output is different — the specification tells the engine to use a stricter
    provider limit — so an output ceiling is tightened rather than refused.

    Args:
        limits: Attempt budget the caller stated.
        capabilities: Backend capability record, which may report a measured window.

    Returns:
        The per-call budget of this attempt.

    Raises:
        BudgetFailure: `BUDGET_EXCEEDED` and retryable when the model window is smaller than the
            requested context budget. Its `limit` detail names the window.
    """
    window = capabilities.context_window_tokens
    if window is not None and window < limits.max_context_tokens:
        raise BudgetFailure(
            ErrorCode.BUDGET_EXCEEDED,
            f"the model accepts at most {window} context tokens per call but the attempt asks for "
            f"{limits.max_context_tokens}; reduce the pinned input and retry",
            details={"limit": window},
            retryable=True,
        )
    output = limits.max_output_tokens
    if capabilities.max_output_tokens is not None:
        output = min(output, capabilities.max_output_tokens)
    return GenerationLimits(
        max_output_tokens=output,
        max_context_tokens=limits.max_context_tokens,
        max_repairs=limits.max_repairs,
    )


def _without_repair(limits: GenerationLimits) -> GenerationLimits:
    """Return the same per-call budget with the gateway's repair disabled.

    Args:
        limits: Budget of the attempt's first call.

    Returns:
        The budget of the semantic repair call: the same window and output ceiling, and no repair of
        its own, because one attempt may spend at most one repair in total.
    """
    return GenerationLimits(
        max_output_tokens=limits.max_output_tokens,
        max_context_tokens=limits.max_context_tokens,
        max_repairs=0,
    )


def _require_call_budget(limits: ExtractionLimits) -> None:
    """Refuse an attempt whose worst case cannot fit the documented call ceiling.

    The reservation covers every call the attempt could make: the first generate with its one
    repair, the semantic repair call, and the transient retries of both. Reserving the worst case
    once, before the first call, means no repair or retry can push the run past its ceiling and no
    mid-attempt refusal can leave a half-recorded attempt behind.

    Args:
        limits: Attempt budget the caller stated.

    Raises:
        BudgetFailure: `BUDGET_EXCEEDED` when the reservation exceeds `limits.max_calls`. It is not
            retryable: the same request would exceed it again.
    """
    worst_case = (2 + limits.max_repairs) * (1 + limits.max_transient_retries)
    if worst_case > limits.max_calls:
        raise BudgetFailure(
            ErrorCode.BUDGET_EXCEEDED,
            f"one extraction attempt can need up to {worst_case} model calls but the run allows "
            f"{limits.max_calls}; no request was made",
            details={"limit": limits.max_calls},
            retryable=False,
        )


def _pinned_inputs(inputs: Sequence[CapturedSource]) -> tuple[InputPin, ...]:
    """Project the pinned captures onto the identifiers and versions the run row records.

    Args:
        inputs: Captured sources the attempt is pinned to, in the caller's order.

    Returns:
        The input record versions in the same order.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when two captures share a snapshot identifier. Those
            would be two versions of one snapshot, so a span naming it could not be attributed to
            one text and verification would have no single answer.
    """
    pins = tuple(
        InputPin(source_id=capture.source_id, version=capture.version) for capture in inputs
    )
    if len({pin.source_id for pin in pins}) != len(pins):
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            f"{INVALID_INPUTS_MESSAGE} Each pinned input must be a different snapshot identifier: "
            "two versions of one snapshot would make a span ambiguous.",
            details={"field": "inputs"},
        )
    return pins


def _checked_key(idempotency_key: str) -> str:
    """Validate the caller's replay key before any row can carry it.

    Args:
        idempotency_key: Caller-supplied key, untrusted text.

    Returns:
        The key unchanged; the run row stores it as supplied.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the key is empty or padded with whitespace,
            because a padded key is a second spelling of one key.
    """
    if not idempotency_key or idempotency_key != idempotency_key.strip():
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT, INVALID_KEY_MESSAGE, details={"field": "idempotency_key"}
        )
    return idempotency_key


def _checked_prompt_version(prompt_version: str) -> str:
    """Validate the prompt version the gateway resolved before a run row records it.

    Args:
        prompt_version: Version the gateway reported for the accepted response.

    Returns:
        The version unchanged.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the value is not a version directory. A run row
            that names a prompt nothing can resolve would make the result unattributable.
    """
    if re.fullmatch(PROMPT_VERSION_PATTERN, prompt_version) is None:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            "the gateway reported a prompt version that is not a version directory; the run row "
            "must name the prompt that produced the result",
            details={"field": "prompt_version"},
        )
    return prompt_version


def _checked_model_version(model: str) -> str:
    """Validate the resolved model identifier before a run row records it.

    Args:
        model: Model identifier the gateway reported.

    Returns:
        The identifier unchanged.

    Raises:
        ValueError: If the value is empty or padded. The gateway's own capability record is
            server-side configuration, so a blank identifier is a composition defect rather than a
            learner-facing failure.
    """
    if not model or model != model.strip():
        raise ValueError("the gateway must report a non-empty resolved model identifier")
    return model


def _repairs_from_error(error: RolewardError) -> int | None:
    """Derive the repair count a failed gateway call reported, when it reported one.

    Args:
        error: The typed failure the attempt ended with.

    Returns:
        The repair calls the gateway used, taken from its documented `attempts` count (responses
        consulted minus the first one), or `None` when the failure states no count. It is never
        guessed: an unknown count stays unknown (T30's rule for a missing figure).
    """
    attempts = error.details.get("attempts")
    # `bool` is an `int` subclass, so it is excluded explicitly: `true` is not a count.
    if isinstance(attempts, int) and not isinstance(attempts, bool) and attempts >= 1:
        return attempts - 1
    return None


def _prompt_version_from_error(error: RolewardError) -> str | None:
    """Read the prompt version a failed gateway call named, when it named a usable one.

    Args:
        error: The typed failure the attempt ended with.

    Returns:
        The version when the error's allowlisted `prompt_version` detail is a version directory,
        otherwise `None`. An unusable value is dropped rather than stored.
    """
    reported = error.details.get("prompt_version")
    if isinstance(reported, str) and re.fullmatch(PROMPT_VERSION_PATTERN, reported) is not None:
        return reported
    return None


def _aggregated_usage(reported: Sequence[Usage]) -> Usage:
    """Combine the usage of every call one attempt made into one honest record.

    Args:
        reported: One usage record per call, in call order, including calls that produced nothing.
            An empty sequence means the attempt made no call at all.

    Returns:
        A record summing each figure every call reported and leaving the rest unset with
        `unknown=True`. A partial total would understate spend, so it is reported as unknown rather
        than as a smaller number (T30).
    """
    if not reported:
        return Usage(unknown=True)
    input_tokens = _summed_tokens([usage.input_tokens for usage in reported])
    output_tokens = _summed_tokens([usage.output_tokens for usage in reported])
    cost = _summed_cost([usage.cost for usage in reported])
    unknown = input_tokens is None or output_tokens is None or cost is None
    return Usage(input_tokens=input_tokens, output_tokens=output_tokens, cost=cost, unknown=unknown)


def _summed_tokens(figures: Sequence[int | None]) -> int | None:
    """Sum one token figure across the calls an attempt made.

    Args:
        figures: The same figure from every call, in call order.

    Returns:
        The total when every call reported the figure, otherwise `None`: an unreported figure stays
        unknown rather than becoming zero (T30).
    """
    if any(figure is None for figure in figures):
        return None
    return sum(figure for figure in figures if figure is not None)


def _summed_cost(figures: Sequence[Decimal | None]) -> Decimal | None:
    """Sum the reported cost across the calls an attempt made.

    Args:
        figures: Reported cost from every call, in call order.

    Returns:
        The exact total when every call recorded a cost, otherwise `None`. A partial total would
        understate spend, so it is unknown instead.
    """
    if any(figure is None for figure in figures):
        return None
    return sum((figure for figure in figures if figure is not None), Decimal(0))


def _elapsed_ms(started_at: datetime, finished_at: datetime) -> int:
    """Measure one attempt's wall-clock duration in whole milliseconds.

    Args:
        started_at: Instant the attempt started at.
        finished_at: Instant the attempt produced its record at.

    Returns:
        Whole milliseconds, clamped at zero: the run row rejects a negative duration, and a clock
        that steps backwards must not turn a completed attempt into an invalid row.
    """
    return max(0, int((finished_at - started_at).total_seconds() * 1000))
