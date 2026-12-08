"""The `live-smoke` developer command: one bounded live run under the shared spend ledger.

Plan §7.3 makes `live-smoke` a developer command rather than a learner operation, and D-20 shares
one $30 ledger between the smoke, the prompt-optimisation run and any live regression. This module
is the command's body: it reads the ledger, reserves the run's worst-case estimate, performs the
capability probe and one bounded generation through LIVE.01's gateway, records what the provider
reported, and produces a report with no credential, no prompt text and no provider body in it.

The sequence, in the order the cap requires
-------------------------------------------
1. Read the ledger for the smoke's owner and refuse with `BUDGET_EXCEEDED` when the remaining
   balance cannot cover the reserved envelope. A refusal writes nothing: no owner row, no run row,
   no spend row.
2. Seed the owner and operation-run rows the ledger rows reference (idempotent, so a rerun appends
   to the same run instead of inventing a second principal).
3. Probe the provider, then record the probe's own aggregate usage. The probe is not free, and
   LIVE.01 returned 95 prompt and 879 completion tokens with no cost for it, which is precisely the
   `estimated` path. `_GenerationUsageRecorder` keeps the adapter's per-completion notifications
   off the ledger while the probe runs, because the probe also returns their aggregate and recording
   both would charge the probe twice while recording only the notifications would miss the streamed
   probe call, which the adapter never notifies.
4. Generate once against a code-owned synthetic prompt with `max_repairs=0`, so the smoke pays for
   one call and a validation failure is a failed smoke rather than a second charge. The gateway's
   `on_usage` listener records each completion before validation, so a refused completion is still
   charged.
5. Finish the reservation and report the ledger account: opening charge, recorded cost, the
   conservative charge for unknown calls, and what remains.

Failure accounting
------------------
A failure that may already have reached the model is recorded as `unknown` (T30): the row keeps no
invented figure, and the ledger charges its per-call ceiling instead of zero. A failure that cannot
have been billed writes nothing, and a budget refusal reports that no call was made.

No key, prompt or provider text
--------------------------------
The credential is a `SecretStr` and only the adapter reads it. The report carries a closed
`ErrorCode`, a closed probe finding, the model identifier and integer micro-USD figures; the
synthetic prompt and context are written to a temporary tree and never logged. Every line this
module logs is a `key=value` record of those closed values.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final

import httpx
from pydantic import SecretStr

from roleward.adapters.llm.live import LiveFailureKind, LiveGateway, LiveProviderError
from roleward.adapters.persistence.spend import SqliteSpendLedger, ensure_ledger_run
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.live import MICRO_USD_PER_USD, LiveSmokeResult, SpendRecord
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.model_gateway import GenerationLimits, ModelGatewayError
from roleward.engine.runtime.errors import RolewardError
from roleward.engine.runtime.live_budget import (
    LIVE_BUDGET_CAP_USD,
    CallCeiling,
    LedgerAccount,
    LiveBudgetGuard,
    ModelCallUsage,
    utc_now,
)

_LOGGER = logging.getLogger(__name__)

#: Task slug of the smoke's code-owned synthetic prompt; no product prompt asset is exercised.
SMOKE_TASK: Final[str] = "live-smoke"

#: Prompt-version directory the synthetic prompt is written under.
SMOKE_PROMPT_VERSION: Final[str] = "v1"

#: Synthetic prompt asset text. It asks for one JSON object and names no learner, job or CV.
SMOKE_PROMPT: Final[str] = (
    "# Live smoke (prompt version v1)\n\n"
    "## Purpose\n\n"
    "Prove the configured provider answers one bounded, validated request.\n\n"
    "## Output\n\n"
    "Return exactly one JSON object with a single `value` field holding the text `ok`.\n"
)

#: Synthetic engine context. Untrusted data by rule; it never reaches a log or a report.
SMOKE_CONTEXT: Final[str] = 'Reply with {"value": "ok"} and nothing else.'

#: Prompt-token ceiling of the smoke's generation and of the probe's own bounded calls.
SMOKE_CONTEXT_TOKENS: Final[int] = 2_048

#: Completion-token ceiling of the smoke's generation, far below Deploy's documented 16,384.
SMOKE_OUTPUT_TOKENS: Final[int] = 512

#: Repairs the smoke allows: none, so the smoke pays for exactly one completion.
SMOKE_MAX_REPAIRS: Final[int] = 0

#: Calls LIVE.01's probe makes at most: baseline, JSON mode, developer role, reasoning effort and
#: one streaming measurement, plus the second streaming call when `stream_options` is refused.
SMOKE_PROBE_CALLS: Final[int] = 6

#: Attempts the smoke's generation may make; one, because no repair is permitted.
SMOKE_GENERATION_CALLS: Final[int] = 1 + SMOKE_MAX_REPAIRS

#: Owner the smoke's ledger rows are scoped to; a dedicated namespace keeps them out of any account.
SMOKE_OWNER: Final[str] = "owner-live-smoke"

#: Fixed run identifier, so a rerun appends spend to the same developer run.
SMOKE_RUN_ID: Final[RunId] = "run:0190f3a0-0000-7000-8000-0000000000d1"

#: Operation name recorded on the smoke's run row. A developer command, not a catalogue operation.
SMOKE_OPERATION: Final[str] = "live_smoke"

#: Failure kinds that cannot have reached the model, so they record no spend at all.
#:
#: Everything else is treated as possibly billed, including a generic connection failure: LIVE.01
#: classifies an unexplained transport error that way, and overstating an unknown charge is the only
#: safe direction for a cap.
UNBILLED_FAILURE_KINDS: Final[frozenset[LiveFailureKind]] = frozenset(
    {
        LiveFailureKind.UNPROBED,
        LiveFailureKind.PROBE_MISMATCH,
        LiveFailureKind.MODEL_MISMATCH,
        LiveFailureKind.AUTHENTICATION,
    }
)

#: Statuses a provider refuses before processing, so they cannot have been billed.
UNBILLED_STATUSES: Final[frozenset[int]] = frozenset({400, 422, 429, 503})


class SmokeOutcome(StrEnum):
    """Closed outcome of one `live-smoke` run (LIVE.02).

    Attributes:
        COMPLETE: The provider answered and the response validated against the smoke's schema.
        FAILED: A call was attempted and the run did not produce a validated result.
        REFUSED: `BUDGET_EXCEEDED` or `POLICY_REJECTED` stopped the run before any call was made.
    """

    COMPLETE = "complete"
    FAILED = "failed"
    REFUSED = "refused"


class LiveSmokeProposal(StrictModel):
    """The smoke's synthetic output schema: one field the provider can satisfy in one token.

    It is code-owned so the smoke depends on no product prompt asset and needs no fixture.
    """

    value: str


@dataclass(frozen=True, slots=True)
class LiveSmokeConfig:
    """The live provider facts the smoke needs, with the credential held as `SecretStr`.

    It mirrors `roleward.api.composition.LiveModelConfig` without binding this module to the API
    layer, so a test can build one directly and the CLI can derive it from validated settings.

    Attributes:
        base_url: Absolute OpenAI-compatible base URL, including the provider's version path.
        model: Provider model identifier recorded for provenance.
        api_key: Provider credential; only the adapter reads its value.
        timeout_seconds: Per-call provider timeout.
        max_retries: Transport retries of one call, 0 or 1.
    """

    base_url: str
    model: str
    api_key: SecretStr
    timeout_seconds: int
    max_retries: int


@dataclass(frozen=True, slots=True)
class LiveSmokeReport:
    """One `live-smoke` run's report: safe facts, integer money and no content.

    The contract's `LiveSmokeResult` describes a run that made a call and has a spend record. A
    refusal makes no call and therefore has no honest spend record — an `unknown` record means a
    call may have happened — so a refusal is reported here with its closed code and the ledger
    account instead, and `result` stays `None`.

    Attributes:
        outcome: Closed outcome of the run.
        budget_usd: The budget the run was checked against, as the exact decimal it was given.
        reserve_micro_usd: The worst-case envelope the run reserved, or the envelope a refused run
            could not reserve. It is what the balance was compared against.
        ledger: The ledger account read after the run, in integer micro-USD.
        budget_checks: Budget checks the guard made, one per attempt.
        probe_findings: Closed probe finding codes, each once; empty when the probe did not run.
        error_code: Closed code that stopped the run, or `None` when it completed.
        result: The contract result, present exactly when a call's spend was recorded.
    """

    outcome: SmokeOutcome
    budget_usd: Decimal
    reserve_micro_usd: int
    ledger: LedgerAccount
    budget_checks: int
    probe_findings: tuple[str, ...] = ()
    error_code: ErrorCode | None = None
    result: LiveSmokeResult | None = None

    def as_summary(self) -> dict[str, object]:
        """Render this report as the JSON object the command logs and can write to a file.

        Returns:
            The closed codes, integer micro-USD figures and the contract result, with no
            credential, prompt text, provider body or endpoint.
        """
        return {
            "budget_usd": _exact_usd(self.budget_usd),
            "budget_checks": self.budget_checks,
            "command": "live-smoke",
            "error_code": None if self.error_code is None else self.error_code.value,
            "ledger": self.ledger.as_summary(),
            "probe_findings": list(self.probe_findings),
            "reserve_micro_usd": self.reserve_micro_usd,
            "result": None if self.result is None else self.result.model_dump(mode="json"),
            "status": self.outcome.value,
        }


@dataclass(frozen=True, slots=True)
class _CallOutcome:
    """What the smoke's provider calls produced, before the ledger account is read.

    Attributes:
        completed: True only when the generation validated against the smoke's schema.
        error_code: Closed code of the failure that stopped the run, or `None` when it completed.
        probe_findings: Closed probe finding codes, each once; empty when the probe did not run.
        generation_record: The spend record the generation wrote, or `None` when the failing call
            cannot have been billed and therefore recorded nothing.
    """

    completed: bool
    error_code: ErrorCode | None
    probe_findings: tuple[str, ...] = ()
    generation_record: SpendRecord | None = None


def run_live_smoke(
    database_path: Path,
    *,
    config: LiveSmokeConfig,
    budget_usd: Decimal,
    transport: httpx.BaseTransport | None = None,
    prompts_root: Path | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> LiveSmokeReport:
    """Run one bounded live smoke under the shared spend ledger and return its report.

    Args:
        database_path: Migrated SQLite file the ledger rows are written to.
        config: Live provider facts, including the credential the adapter reads.
        budget_usd: Budget to check the run against, at most the owner's $30 cap.
        transport: Optional `httpx` transport; the offline suite supplies a mock one.
        prompts_root: Directory holding the versioned prompt tree, or `None` to write the smoke's
            code-owned synthetic prompt into a temporary tree.
        clock: Instant source for ledger timestamps, injectable so a test needs no wall clock.

    Returns:
        The report, whether the run completed, failed or was refused.

    Raises:
        ValueError: If the budget is not positive, exceeds the owner's cap, or needs more than six
            decimal places to be exact in micro-USD. D-20 makes the cap the owner's decision rather
            than a command-line flag.
    """
    cap_micro_usd = _budget_micro_usd(budget_usd)
    ceiling = CallCeiling(
        context_tokens=SMOKE_CONTEXT_TOKENS,
        output_tokens=SMOKE_OUTPUT_TOKENS,
        calls=SMOKE_PROBE_CALLS + SMOKE_GENERATION_CALLS,
    )
    scope = Scope(owner_id=SMOKE_OWNER, journey_id=None)
    engine = create_sqlite_engine(database_path)
    try:
        ledger = SqliteSpendLedger(engine)
        guard = LiveBudgetGuard(
            ledger=ledger,
            scope=scope,
            model=config.model,
            cap_micro_usd=cap_micro_usd,
            ceiling=ceiling,
            clock=clock,
        )
        try:
            reservation = guard.reserve(SMOKE_RUN_ID)
        except RolewardError as refusal:
            return _refused_report(
                refusal=refusal,
                budget_usd=budget_usd,
                ledger=guard.account(),
                checks=guard.checks,
                reserve_micro_usd=guard.ceiling.estimate_micro_usd,
            )
        ensure_ledger_run(
            engine,
            scope=scope,
            run_id=SMOKE_RUN_ID,
            operation=SMOKE_OPERATION,
            started_at=clock(),
        )
        recorder = _GenerationUsageRecorder(guard)
        outcome: _CallOutcome | None = None
        interrupted: RolewardError | None = None
        with _prompt_tree(prompts_root) as root:
            gateway = LiveGateway(
                base_url=config.base_url,
                model=config.model,
                api_key=config.api_key,
                timeout_seconds=config.timeout_seconds,
                max_retries=config.max_retries,
                transport=transport,
                prompts_root=root,
                prompt_version=SMOKE_PROMPT_VERSION,
                before_call=guard.before_call,
                on_usage=recorder,
            )
            try:
                outcome = _run_calls(gateway=gateway, guard=guard, recorder=recorder)
            except RolewardError as caught:
                # A budget refusal mid-run still closes the reservation and reports the spend.
                interrupted = caught
            finally:
                gateway.close()
        guard.finish()
        account = guard.account()
        if interrupted is not None:
            return _refused_report(
                refusal=interrupted,
                budget_usd=budget_usd,
                ledger=account,
                checks=guard.checks,
                reserve_micro_usd=reservation.estimate_micro_usd,
            )
        if outcome is None:
            raise RuntimeError("the live smoke produced neither a call outcome nor a refusal")
        return _report(
            outcome=outcome,
            budget_usd=budget_usd,
            reserve_micro_usd=reservation.estimate_micro_usd,
            account=account,
            checks=guard.checks,
            config=config,
        )
    finally:
        engine.dispose()


def write_report(report: LiveSmokeReport, path: Path) -> None:
    """Write one report's JSON summary to a file as the command's durable evidence.

    Args:
        report: The report to serialise.
        path: Destination file; its parent directory is created.

    Returns:
        None. The file is UTF-8 with sorted keys and exactly one trailing newline, so two runs with
        the same figures produce the same bytes.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report.as_summary(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def log_report(report: LiveSmokeReport) -> None:
    """Log one report as a single structured JSON record on this module's logger.

    Args:
        report: The report to log. It carries no credential, prompt text or provider body.

    Returns:
        None. A developer reads the record from the process log; nothing is printed directly.
    """
    _LOGGER.info("live_smoke.report %s", json.dumps(report.as_summary(), sort_keys=True))


class _GenerationUsageRecorder:
    """Route the gateway's usage notifications to the ledger for the generation only.

    LIVE.01 notifies every completion it parses, the capability probe's included, while the probe
    also returns the aggregate usage of all its calls. Recording both would charge the probe twice,
    and recording only the notifications would miss the streamed probe call, which the adapter
    parses inside its request loop and never notifies. The probe's notifications are therefore
    ignored and its aggregate is recorded once, so every probe call is charged exactly once.

    A probe that fails after some calls succeeded records nothing here. A possibly billed failure
    then charges one conservative `unknown` ceiling, which is at least those calls' real cost; a
    failure the provider refused before processing (an authentication refusal, say) writes nothing.
    """

    def __init__(self, guard: LiveBudgetGuard) -> None:
        """Bind the recorder to the run's reserved guard.

        Args:
            guard: The guard whose `observe` writes one ledger row per completion.
        """
        self._guard = guard
        self.recording = False

    def __call__(self, usage: ModelCallUsage) -> None:
        """Record one completion's usage once the generation has started.

        Args:
            usage: The provider's reported figures for one completion.

        Returns:
            None. Notifications received while the probe measures are ignored on purpose.
        """
        if self.recording:
            self._guard.observe(usage)


def _run_calls(
    *, gateway: LiveGateway, guard: LiveBudgetGuard, recorder: _GenerationUsageRecorder
) -> _CallOutcome:
    """Probe the provider, record the probe's own spend and generate one validated proposal.

    The probe's aggregate usage is recorded as one `estimated` row when the provider reported tokens
    and as one `unknown` row when it reported none: the probe is real spend and LIVE.01 already
    measured 95 prompt and 879 completion tokens for it.

    Args:
        gateway: Live gateway wired to the guard's budget check and the usage recorder.
        guard: The reserved guard this run records its spend through.
        recorder: The listener the gateway notifies; it records only once the generation starts.

    Returns:
        The call outcome, including the closed code of a failure and the spend record the
        generation wrote when it wrote one.

    Raises:
        RolewardError: A budget refusal raised by the guard's check, unchanged, so the caller
            reports the run as refused rather than failed.
    """
    try:
        probe = gateway.probe()
    except LiveProviderError as failure:
        _record_possible_charge(guard, failure)
        return _CallOutcome(completed=False, error_code=failure.code)
    guard.record_usage(
        input_tokens=probe.usage.input_tokens,
        output_tokens=probe.usage.output_tokens,
        reported_cost=probe.usage.cost,
    )
    findings = tuple(finding.value for finding in probe.findings)
    _LOGGER.info(
        "live_smoke.probe findings=%s usage_unknown=%s",
        ",".join(findings) or "none",
        probe.usage.unknown,
    )
    limits = GenerationLimits(
        max_output_tokens=SMOKE_OUTPUT_TOKENS,
        max_context_tokens=SMOKE_CONTEXT_TOKENS,
        max_repairs=SMOKE_MAX_REPAIRS,
    )
    # The probe's aggregate row is written; from here each completion records its own row.
    recorder.recording = True
    before = len(guard.recorded)
    try:
        gateway.generate(SMOKE_TASK, SMOKE_CONTEXT, LiveSmokeProposal, limits)
    except ModelGatewayError as failure:
        # The completion's usage is recorded before validation, so the charge is already a row.
        return _CallOutcome(
            completed=False,
            error_code=failure.code,
            probe_findings=findings,
            generation_record=_generation_record(guard, before),
        )
    except LiveProviderError as failure:
        _record_possible_charge(guard, failure)
        return _CallOutcome(
            completed=False,
            error_code=failure.code,
            probe_findings=findings,
            generation_record=_generation_record(guard, before),
        )
    return _CallOutcome(
        completed=True,
        error_code=None,
        probe_findings=findings,
        generation_record=_generation_record(guard, before),
    )


def _generation_record(guard: LiveBudgetGuard, before: int) -> SpendRecord | None:
    """Return the spend record the generation itself wrote, when it wrote one.

    Args:
        guard: The run's guard.
        before: How many records existed before the generation, so the probe's own row is excluded.

    Returns:
        The generation's last record, or `None` when the failing call recorded no row because it
        cannot have been billed.
    """
    recorded = guard.recorded[before:]
    return recorded[-1] if recorded else None


def _record_possible_charge(guard: LiveBudgetGuard, failure: LiveProviderError) -> None:
    """Record an `unknown` spend row when a failed call may already have been billed.

    Args:
        guard: The run's reserved guard.
        failure: The typed provider failure, whose kind and status decide the billing risk.

    Returns:
        None. A failure that cannot have reached the model writes no row at all, so a refused
        credential is not reported as an unknown charge.
    """
    if failure.kind in UNBILLED_FAILURE_KINDS:
        return
    if failure.status in UNBILLED_STATUSES:
        return
    guard.record_unknown()


def _report(
    *,
    outcome: _CallOutcome,
    budget_usd: Decimal,
    reserve_micro_usd: int,
    account: LedgerAccount,
    checks: int,
    config: LiveSmokeConfig,
) -> LiveSmokeReport:
    """Build the report for a run that reached its reservation and possibly made calls.

    Args:
        outcome: The run's closed call outcome.
        budget_usd: Budget the run was checked against.
        reserve_micro_usd: The reserved worst-case envelope.
        account: Ledger account read after the run.
        checks: Budget checks the guard made.
        config: Live provider facts the report names for provenance.

    Returns:
        The report, with the contract result when the generation wrote a spend record.

    Raises:
        RolewardError: `BUDGET_EXCEEDED` when the recorded spend has meanwhile exceeded the cap, so
            the report cannot describe a consistent budget.
    """
    budget = account.require_budget()
    result: LiveSmokeResult | None = None
    if outcome.generation_record is not None and outcome.error_code is not None:
        result = LiveSmokeResult(
            model=config.model,
            prompt_version=SMOKE_PROMPT_VERSION,
            status=OperationStatus.FAILED,
            spend=outcome.generation_record,
            budget=budget,
            failures=(outcome.error_code,),
        )
    elif outcome.generation_record is not None:
        result = LiveSmokeResult(
            model=config.model,
            prompt_version=SMOKE_PROMPT_VERSION,
            status=OperationStatus.COMPLETE,
            spend=outcome.generation_record,
            budget=budget,
        )
    report = LiveSmokeReport(
        outcome=SmokeOutcome.COMPLETE if outcome.completed else SmokeOutcome.FAILED,
        budget_usd=budget_usd,
        reserve_micro_usd=reserve_micro_usd,
        ledger=account,
        budget_checks=checks,
        probe_findings=outcome.probe_findings,
        error_code=outcome.error_code,
        result=result,
    )
    log_report(report)
    return report


def _refused_report(
    *,
    refusal: RolewardError,
    budget_usd: Decimal,
    ledger: LedgerAccount,
    checks: int,
    reserve_micro_usd: int,
) -> LiveSmokeReport:
    """Build the report for a run the ledger refused before or between its calls.

    Args:
        refusal: The typed refusal, whose closed code the report carries.
        budget_usd: Budget the run was checked against.
        ledger: Ledger account read after the refusal.
        checks: Budget checks the guard made before the refusal.
        reserve_micro_usd: The envelope the run reserved, or the one a refused run could not.

    Returns:
        The refusal report. A refusal before the first call carries no spend record because no call
        was made, and logging it records the refusal as the run's outcome.
    """
    _LOGGER.info("live_smoke.refused code=%s", refusal.code.value)
    report = LiveSmokeReport(
        outcome=SmokeOutcome.REFUSED,
        budget_usd=budget_usd,
        reserve_micro_usd=reserve_micro_usd,
        ledger=ledger,
        budget_checks=checks,
        error_code=refusal.code,
    )
    log_report(report)
    return report


class _PromptTree:
    """A temporary versioned prompt tree holding the smoke's one synthetic asset.

    It exists so the command needs no product prompt asset and no new committed file: the smoke asks
    one question and pays one small call, and a temporary tree keeps that text out of the versioned
    prompt set the offline suite pins.
    """

    def __init__(self, root: Path | None) -> None:
        """Prepare the tree, creating a temporary directory when no root was supplied.

        Args:
            root: Existing prompt root to use unchanged, or `None` to create a temporary one.
        """
        self._provided = root
        self._temporary: TemporaryDirectory[str] | None = None

    def __enter__(self) -> Path:
        """Return the prompt root, writing the synthetic asset into a fresh temporary tree.

        Returns:
            The prompt root the gateway resolves `tasks/<task>/<version>/prompt.md` under.
        """
        if self._provided is not None:
            return self._provided
        self._temporary = TemporaryDirectory(prefix="roleward-live-smoke-")
        root = Path(self._temporary.name)
        directory = root / "tasks" / SMOKE_TASK / SMOKE_PROMPT_VERSION
        directory.mkdir(parents=True)
        (directory / "prompt.md").write_text(SMOKE_PROMPT, encoding="utf-8")
        return root

    def __exit__(self, *_: object) -> None:
        """Remove the temporary tree, if one was created.

        Args:
            *_: Exception details, which this context manager does not suppress.
        """
        if self._temporary is not None:
            self._temporary.cleanup()
            self._temporary = None


def _prompt_tree(root: Path | None) -> _PromptTree:
    """Return the context manager for the smoke's prompt tree.

    Args:
        root: Existing prompt root to use, or `None` for a temporary one.

    Returns:
        The context manager the caller enters around the provider calls.
    """
    return _PromptTree(root)


def _budget_micro_usd(budget_usd: Decimal) -> int:
    """Convert the command's dollar budget to exact integer micro-USD, refusing to exceed the cap.

    Args:
        budget_usd: Budget in US dollars, at most the owner's $30 cap (D-20).

    Returns:
        The budget in integer micro-USD.

    Raises:
        ValueError: If the budget is not positive, exceeds `LIVE_BUDGET_CAP_USD`, or needs more than
            six decimal places. The cap is an owner decision, so a command-line value above it is
            refused rather than silently lowered.
    """
    if budget_usd <= 0:
        raise ValueError("budget_usd must be positive")
    if budget_usd > LIVE_BUDGET_CAP_USD:
        raise ValueError(
            f"budget_usd {_exact_usd(budget_usd)} exceeds the owner's {LIVE_BUDGET_CAP_USD} USD "
            "live cap; D-20 makes the cap an owner decision rather than a command-line flag"
        )
    try:
        scaled = (budget_usd * MICRO_USD_PER_USD).to_integral_value()
    except InvalidOperation as error:
        raise ValueError("budget_usd must be a decimal amount") from error
    if scaled != budget_usd * MICRO_USD_PER_USD:
        raise ValueError("budget_usd needs at most six decimal places to be exact in micro-USD")
    return int(scaled)


def _exact_usd(amount: Decimal) -> str:
    """Render a dollar amount as exact decimal text for a report.

    Args:
        amount: Non-negative amount in US dollars.

    Returns:
        The amount without an exponent and without a float, so no report carries a rounded dollar
        figure.
    """
    return format(amount.normalize(), "f")


__all__ = [
    "LiveSmokeConfig",
    "LiveSmokeProposal",
    "LiveSmokeReport",
    "SmokeOutcome",
    "run_live_smoke",
    "write_report",
]
