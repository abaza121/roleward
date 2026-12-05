"""Live spend policy: Deploy's prices, the pre-call reserve and the charge after the call.

Plan §7.2 makes `spend_ledger` "the hard-cap source", plan §7.3 puts the budget check "before the
call and the spend record after it", and ADR-013/D-20 fix the cap at $30 with the published prices
of $0.05 per million input tokens, $0.17 per million output tokens and $0.01 per million cached
input tokens. This module is that policy. It holds no storage, opens no socket and calls no model:
the ledger rows belong to `roleward.adapters.persistence.spend`, the live transport is LIVE.01's
gateway, and this module is the arithmetic and the two decisions between them.

Four rules shape it.

**Money is integer micro-USD.** A price is an integer number of micro-USD per one million tokens, so
pricing a token count is exact integer arithmetic. Every fractional micro-USD rounds *up* — a
reservation that rounded down would be a call the remaining budget could not actually pay for, and a
charge that rounded down would understate what the owner spent. Nothing here compares, stores or
reports a float.

**Reserve before, record after.** `LiveBudgetGuard.reserve` prices the worst case of the run — every
call it may make, at every token ceiling it may use — and refuses with `BUDGET_EXCEEDED` before any
call when the remaining balance cannot cover it. After each call the guard writes one
`spend_ledger` row: `reported` when the provider priced the call, `estimated` when it reported
tokens but no cost, `unknown` when it reported neither.

**Unknown is a charge, never a zero.** A provider that reports nothing does not make a call free
(T30; Engine Spec §4.4). The ledger row keeps the basis `unknown` with no invented figure, and the
balance charges the conservative per-call ceiling for it, so a string of unreported calls still
moves the budget towards the cap.

**A retry needs a fresh check.** `LiveBudgetGuard.before_call` is the adapter's `BudgetCheck` seam:
it re-reads the ledger before *every* attempt, so a retry after a possibly billed attempt is decided
on the balance the ledger holds now, not on the balance read before the first attempt.

Opening balance (a recorded fact, not zero)
-------------------------------------------
LIVE.01 ran an opt-in probe and its live suite against Deploy before this ledger existed, so the
ledger cannot start at zero without overstating the remaining budget. `OPENING_BALANCE` records what
is measured and marks the rest unknown:

* The probe reported 95 prompt and 879 completion tokens with cost `null`. At the published prices
  that is ceil(95 × 50 000 / 1 000 000) + ceil(879 × 170 000 / 1 000 000) = 5 + 150 = 155 micro-USD,
  with basis `estimated` because the provider reported tokens but no cost.
* The live suite's own generation was never metered. It made one bounded call with a 2 048-token
  context ceiling and a 1 024-token completion ceiling, which prices at
  ceil(2 048 × 50 000 / 1 000 000) + ceil(1 024 × 170 000 / 1 000 000) = 103 + 175 = 278 micro-USD,
  with basis `unknown` because no token figure exists for it. Charging that ceiling rather than zero
  is what makes the remaining budget honest.

The opening charge is 155 + 278 = 433 micro-USD, so the remaining budget at the start of this card
is 30 000 000 − 433 = 29 999 567 micro-USD ($29.999567). The $30 cap is unchanged.

Offline work never consults any of this: nothing here is imported by the engine's operation path,
and only a developer command builds a guard (ADR-013 consequence 1).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from threading import Lock
from typing import Final, Protocol

from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.live import (
    MICRO_USD_PER_USD,
    BudgetState,
    SpendBasis,
    SpendRecord,
    micro_usd_for_tokens,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.model_gateway import GenerationLimits
from roleward.engine.runtime.errors import BudgetFailure, RolewardError

_LOGGER = logging.getLogger(__name__)

#: Published input price in micro-USD per one million tokens (ADR-013: $0.05 per million).
INPUT_PRICE_MICRO_USD_PER_MTOKENS: Final[int] = 50_000

#: Published output price in micro-USD per one million tokens (ADR-013: $0.17 per million).
OUTPUT_PRICE_MICRO_USD_PER_MTOKENS: Final[int] = 170_000

#: Published cached-input price in micro-USD per one million tokens (ADR-013: $0.01 per million).
CACHED_INPUT_PRICE_MICRO_USD_PER_MTOKENS: Final[int] = 10_000

#: The owner's hard live-model cap in whole US dollars (D-20; owner decision O-3).
LIVE_BUDGET_CAP_USD: Final[Decimal] = Decimal("30")

#: The same cap in integer micro-USD, the ledger's only money unit.
LIVE_BUDGET_CAP_MICRO_USD: Final[int] = 30 * MICRO_USD_PER_USD

#: Prompt tokens the LIVE.01 probe reported, with no cost figure beside them.
OPENING_PROBE_INPUT_TOKENS: Final[int] = 95

#: Completion tokens the LIVE.01 probe reported, with no cost figure beside them.
OPENING_PROBE_OUTPUT_TOKENS: Final[int] = 879

#: Bounded context ceiling the LIVE.01 live suite's own generation used, never metered.
OPENING_SUITE_CONTEXT_TOKENS: Final[int] = 2_048

#: Bounded completion ceiling the same generation used, never metered.
OPENING_SUITE_OUTPUT_TOKENS: Final[int] = 1_024

#: Safe text one budget refusal carries. It names the ledger and the unit, never a value.
BUDGET_REFUSED_MESSAGE: Final[str] = (
    "The live budget cannot cover the next call, so no call is made; the ledger counts recorded "
    "spend and charges every unreported call at its conservative ceiling."
)

#: Safe text a live call outside a reservation carries. It is a policy refusal, not a budget one.
UNRESERVED_CALL_MESSAGE: Final[str] = (
    "A live call ran without a reserved budget envelope; every live call reserves its worst-case "
    "estimate first, so the call is refused before it reaches the provider."
)


def utc_now() -> datetime:
    """Return the current instant as the aware UTC timestamp a spend record requires.

    Returns:
        A timezone-aware UTC instant. A caller with a deterministic clock injects its own.
    """
    return datetime.now(tz=UTC)


def price_micro_usd(*, input_tokens: int, output_tokens: int, cached_input_tokens: int = 0) -> int:
    """Price one call's token counts at Deploy's published prices, in integer micro-USD.

    Each component is priced separately and rounded up, so the total can never be smaller than the
    exact sum and a repeated small call cannot slip under a remaining-budget check. Cached prompt
    tokens are billed at the cached price and the rest of the prompt at the input price, because the
    provider counts cached tokens inside `prompt_tokens`. A contradictory cached count above the
    prompt count earns no discount: the whole prompt is priced at the input rate, which overstates
    rather than understates the call.

    Args:
        input_tokens: Prompt tokens the provider reported, or the context ceiling of an estimate.
        output_tokens: Completion tokens reported, or the completion ceiling of an estimate.
        cached_input_tokens: Cached prompt tokens, a subset of `input_tokens` when reported.

    Returns:
        The cost in whole micro-USD, rounded up, and exactly zero for a call with no tokens.

    Raises:
        ValueError: If any count is negative. A negative count is a caller defect, and a negative
            price component would credit the ledger.
    """
    if min(input_tokens, output_tokens, cached_input_tokens) < 0:
        raise ValueError(
            "token counts cannot be negative; a negative count would credit the ledger"
        )
    output = micro_usd_for_tokens(
        tokens=output_tokens, price_micro_usd_per_million_tokens=OUTPUT_PRICE_MICRO_USD_PER_MTOKENS
    )
    if cached_input_tokens > input_tokens:
        # Contradictory figures: claim no cache discount rather than price the prompt below input.
        prompt = micro_usd_for_tokens(
            tokens=input_tokens,
            price_micro_usd_per_million_tokens=INPUT_PRICE_MICRO_USD_PER_MTOKENS,
        )
        return prompt + output
    cached = micro_usd_for_tokens(
        tokens=cached_input_tokens,
        price_micro_usd_per_million_tokens=CACHED_INPUT_PRICE_MICRO_USD_PER_MTOKENS,
    )
    billable = micro_usd_for_tokens(
        tokens=input_tokens - cached_input_tokens,
        price_micro_usd_per_million_tokens=INPUT_PRICE_MICRO_USD_PER_MTOKENS,
    )
    return billable + cached + output


def reported_cost_micro_usd(cost: Decimal) -> int:
    """Convert a provider-reported dollar cost to integer micro-USD, rounding up.

    Deploy reports tokens rather than a price, so this path exists for a provider that supplies a
    cost figure. Rounding up keeps the ledger from understating a spend the provider already made.

    Args:
        cost: Non-negative, finite amount in whole US dollars.

    Returns:
        The amount in whole micro-USD, rounded up.

    Raises:
        ValueError: If the amount is negative, not finite or not a decimal number. A malformed cost
            is a provider defect, and inventing a value for it would misstate the ledger.
    """
    if not cost.is_finite():
        raise ValueError("a reported cost must be a finite amount")
    if cost < 0:
        raise ValueError("a reported cost cannot be negative; it would credit the ledger")
    try:
        scaled = (cost * MICRO_USD_PER_USD).to_integral_value(rounding=ROUND_CEILING)
    except InvalidOperation as error:
        raise ValueError("a reported cost must be a decimal amount") from error
    return int(scaled)


@dataclass(frozen=True, slots=True)
class CallCeiling:
    """Conservative token envelope one live call, or one whole run, is priced at.

    A reservation has to cover the worst case rather than the expected case: the caller's token
    ceilings are the most a call may bill, and `calls` is how many calls the run may make — one
    attempt plus the repairs `GenerationLimits` permits. Pricing that envelope before the first call
    is what stops a run from overshooting the cap by its own retries.

    Attributes:
        context_tokens: Prompt-token ceiling of one call.
        output_tokens: Completion-token ceiling of one call.
        calls: Calls the envelope covers, at least one.
    """

    context_tokens: int
    output_tokens: int
    calls: int = 1

    def __post_init__(self) -> None:
        """Reject an envelope no call can be priced from.

        Raises:
            ValueError: If a ceiling or the call count is not positive. A zero or negative ceiling
                would reserve nothing for a call that still costs money.
        """
        if self.context_tokens < 1:
            raise ValueError("context_tokens must be positive")
        if self.output_tokens < 1:
            raise ValueError("output_tokens must be positive")
        if self.calls < 1:
            raise ValueError("calls must be at least one")

    @classmethod
    def for_limits(cls, limits: GenerationLimits) -> CallCeiling:
        """Derive the envelope one generation call may bill from the caller's limits.

        Args:
            limits: Caller budget, including the repairs the gateway may spend on validation.

        Returns:
            The ceiling with `calls` set to the first attempt plus every permitted repair.
        """
        return cls(
            context_tokens=limits.max_context_tokens,
            output_tokens=limits.max_output_tokens,
            calls=1 + limits.max_repairs,
        )

    @property
    def per_call_micro_usd(self) -> int:
        """Return the conservative cost of one call in integer micro-USD.

        Returns:
            The context ceiling priced at the input rate plus the output ceiling at the output rate,
            with no cache discount assumed.
        """
        return price_micro_usd(
            input_tokens=self.context_tokens,
            output_tokens=self.output_tokens,
            cached_input_tokens=0,
        )

    @property
    def estimate_micro_usd(self) -> int:
        """Return the conservative cost of the whole envelope in integer micro-USD.

        Returns:
            The per-call ceiling multiplied by the calls the envelope covers.
        """
        return self.per_call_micro_usd * self.calls


@dataclass(frozen=True, slots=True)
class OpeningBalance:
    """Live spend that happened before the ledger existed, and its conservative charge.

    The figures are recorded facts rather than a configuration: changing one means a new
    measurement against the provider, not a setting. `probe_cost_micro_usd` is the estimate for a
    call whose token counts the provider did report, and `unmetered_charge_micro_usd` is the ceiling
    charged for a call it did not meter at all, so neither can be read as zero (T30).

    Attributes:
        probe_input_tokens: Prompt tokens the LIVE.01 probe reported.
        probe_output_tokens: Completion tokens the LIVE.01 probe reported.
        probe_cached_input_tokens: Cached prompt tokens the probe reported, zero when none were
            reported.
        probe_cost_micro_usd: The probe's token counts priced at the published rates.
        unmetered_calls: Calls the live suite made that no ledger row describes, at least one.
        unmetered_input_tokens: Context ceiling of one unmetered call, used to price it.
        unmetered_output_tokens: Completion ceiling of one unmetered call, used to price it.
        unmetered_charge_micro_usd: The ceiling charged for those calls.
    """

    probe_input_tokens: int
    probe_output_tokens: int
    probe_cached_input_tokens: int
    probe_cost_micro_usd: int
    unmetered_calls: int
    unmetered_input_tokens: int
    unmetered_output_tokens: int
    unmetered_charge_micro_usd: int

    @property
    def total_charge_micro_usd(self) -> int:
        """Return the whole opening charge in integer micro-USD.

        Returns:
            The probe's priced estimate plus the charge for the unmetered calls, never zero.
        """
        return self.probe_cost_micro_usd + self.unmetered_charge_micro_usd


def _measured_opening_balance() -> OpeningBalance:
    """Build the opening balance from the recorded LIVE.01 measurements.

    Returns:
        The balance with both charges priced from the published rates, so the documented arithmetic
        and the runtime figure cannot drift apart.
    """
    probe_cost = price_micro_usd(
        input_tokens=OPENING_PROBE_INPUT_TOKENS,
        output_tokens=OPENING_PROBE_OUTPUT_TOKENS,
        cached_input_tokens=0,
    )
    unmetered = price_micro_usd(
        input_tokens=OPENING_SUITE_CONTEXT_TOKENS, output_tokens=OPENING_SUITE_OUTPUT_TOKENS
    )
    return OpeningBalance(
        probe_input_tokens=OPENING_PROBE_INPUT_TOKENS,
        probe_output_tokens=OPENING_PROBE_OUTPUT_TOKENS,
        probe_cached_input_tokens=0,
        probe_cost_micro_usd=probe_cost,
        unmetered_calls=1,
        unmetered_input_tokens=OPENING_SUITE_CONTEXT_TOKENS,
        unmetered_output_tokens=OPENING_SUITE_OUTPUT_TOKENS,
        unmetered_charge_micro_usd=unmetered,
    )


#: Spend that predates the ledger: the LIVE.01 probe (estimated) and its live suite (unknown).
#:
#: 155 + 278 = 433 micro-USD, so the honest starting balance is 30 000 000 − 433 = 29 999 567.
OPENING_BALANCE: Final[OpeningBalance] = _measured_opening_balance()


@dataclass(frozen=True, slots=True)
class SpendTotals:
    """What the ledger rows hold for one owner, as the adapter reports them.

    Attributes:
        records: Ledger rows the scope holds.
        recorded_cost_micro_usd: Sum of the integer costs those rows recorded.
        unknown_calls: Rows whose basis is `unknown`, so a call happened without a figure.
    """

    records: int
    recorded_cost_micro_usd: int
    unknown_calls: int


class SpendLedger(Protocol):
    """Storage seam the guard reads before a call and writes after it (plan §7.2).

    The engine defines the seam and an adapter implements it, so the policy above holds no SQL and
    no driver. `totals` must be owner-wide, because the $30 cap is the owner's and is shared by the
    smoke, the prompt-optimisation run and any live regression; `append` must refuse a record whose
    run is not visible in the caller's scope rather than attach a spend row to a foreign run.
    """

    def totals(self, scope: Scope) -> SpendTotals:
        """Return the recorded totals one owner's ledger holds.

        Args:
            scope: Authenticated owner and optional journey; the cap is counted per owner.

        Returns:
            The row count, the summed cost and the count of unknown-basis rows.
        """
        ...

    def append(self, scope: Scope, record: SpendRecord) -> None:
        """Append one spend record inside the caller's scope.

        Args:
            scope: Authenticated owner and optional journey the row is written with.
            record: Already validated record with integer micro-USD cost, or no cost when unknown.

        Raises:
            RolewardError: `NOT_FOUND` when the record's run is not visible in the scope, so a spend
                row can never be attached to another owner's run.
        """
        ...


class ModelCallUsage(Protocol):
    """Read-only token and cost figures one provider completion reported (LIVE.01's `on_usage`).

    The engine cannot import the adapter's `ProviderUsage`, and it should not need to: this protocol
    states only the four figures the ledger records, as read-only properties so a frozen record
    satisfies it structurally.
    """

    @property
    def input_tokens(self) -> int | None:
        """Return the reported prompt tokens, or `None` when unreported."""
        ...

    @property
    def output_tokens(self) -> int | None:
        """Return the reported completion tokens, or `None` when unreported."""
        ...

    @property
    def cached_input_tokens(self) -> int | None:
        """Return the reported cached prompt tokens, or `None` when unreported."""
        ...

    @property
    def cost(self) -> Decimal | None:
        """Return the provider-reported cost in US dollars, or `None` when unreported."""
        ...


class BudgetRefusedFailure(BudgetFailure):
    """The remaining live budget cannot cover the next call, so the call is not made (D-20).

    It is the one refusal LIVE.02 must raise with `BUDGET_EXCEEDED`. The cap and the spend that
    exhausted it travel in `details` as integer micro-USD, and the estimate that did not fit travels
    in the message as an integer, so no report has to parse a dollar amount.

    Attributes:
        code: Always `BUDGET_EXCEEDED`.
        message: The fixed sentence in `BUDGET_REFUSED_MESSAGE` plus the integer estimate.
        details: `limit` (the cap) and `usage` (recorded spend), both whole micro-USD.
        retryable: False: nothing in the request changes the balance, so a retry would be refused
            identically until the owner reviews the ledger.
    """

    def __init__(
        self, *, limit_micro_usd: int, spent_micro_usd: int, estimate_micro_usd: int
    ) -> None:
        """Build the refusal from the cap, the spend and the estimate that did not fit.

        Args:
            limit_micro_usd: The owner's cap in whole micro-USD.
            spent_micro_usd: Recorded spend in whole micro-USD, opening balance included.
            estimate_micro_usd: The conservative estimate the remaining balance could not cover.

        Raises:
            ValueError: If any figure is negative. A negative figure would describe a credit.
        """
        if min(limit_micro_usd, spent_micro_usd, estimate_micro_usd) < 0:
            raise ValueError("a budget refusal reports non-negative micro-USD figures")
        super().__init__(
            ErrorCode.BUDGET_EXCEEDED,
            f"{BUDGET_REFUSED_MESSAGE} The next call needs {estimate_micro_usd} micro-USD.",
            details={"limit": limit_micro_usd, "usage": spent_micro_usd},
            retryable=False,
        )


class UnreservedLiveCallFailure(RolewardError):
    """A live call ran without a reserved budget envelope, so it is refused before spending.

    Attributes:
        code: Always `POLICY_REJECTED`: a live call outside the ledger is a policy violation rather
            than an exhausted budget.
        message: The fixed sentence in `UNRESERVED_CALL_MESSAGE`.
        details: Empty; the refusal carries no identifier and no amount.
        retryable: False: the caller must reserve first, not repeat the call.
    """

    def __init__(self) -> None:
        """Build the policy refusal with its fixed, safe text."""
        super().__init__(
            ErrorCode.POLICY_REJECTED,
            UNRESERVED_CALL_MESSAGE,
            details={},
            retryable=False,
        )


@dataclass(frozen=True, slots=True)
class Reservation:
    """One run's reserved worst-case envelope, held for the duration of its calls.

    Attributes:
        run_id: Operation run the reservation belongs to.
        estimate_micro_usd: Worst-case cost of the run, in integer micro-USD.
        calls: Calls the envelope covers.
        budget_before: Ledger balance read immediately before the reservation was taken.
    """

    run_id: RunId
    estimate_micro_usd: int
    calls: int
    budget_before: BudgetState


@dataclass(frozen=True, slots=True)
class LedgerAccount:
    """One read of the ledger with the opening balance and the unknown-usage charge applied.

    `spent_micro_usd` is deliberately not only the sum of recorded costs: an `unknown` row means a
    call happened whose price nobody knows, so the account charges it at the conservative per-call
    ceiling. Every figure is integer micro-USD, so a report can be compared without a float.

    Attributes:
        cap_micro_usd: The cap this account was read against, in integer micro-USD.
        opening_charge_micro_usd: Charge for the spend that predates the ledger.
        recorded_cost_micro_usd: Sum of the costs the ledger rows recorded.
        records: Ledger rows the owner holds.
        unknown_calls: Rows whose basis is `unknown`.
        unknown_charge_micro_usd: Conservative charge for those rows.
        spent_micro_usd: Opening charge plus recorded cost plus unknown charge.
        remaining_micro_usd: `cap - spent`; negative only when a lower cap was configured after
            spend that already exceeded it.
    """

    cap_micro_usd: int
    opening_charge_micro_usd: int
    recorded_cost_micro_usd: int
    records: int
    unknown_calls: int
    unknown_charge_micro_usd: int
    spent_micro_usd: int
    remaining_micro_usd: int

    @property
    def over_cap(self) -> bool:
        """Report whether the recorded spend already exceeds the cap.

        Returns:
            True when no call may run, which happens when the configured cap is lower than spend
            already recorded (for example a smaller `--budget-usd` on a later run).
        """
        return self.spent_micro_usd > self.cap_micro_usd

    @property
    def budget(self) -> BudgetState | None:
        """Return the contract budget state, or `None` when the spend already exceeds the cap.

        Returns:
            The `BudgetState` with `remaining == cap - spent`, or `None` for a ledger that is over
            its cap and so cannot be described by a valid contract model.
        """
        if self.over_cap:
            return None
        return BudgetState(
            cap_micro_usd=self.cap_micro_usd,
            spent_micro_usd=self.spent_micro_usd,
            remaining_micro_usd=self.remaining_micro_usd,
        )

    def covers(self, estimate_micro_usd: int) -> bool:
        """Report whether the remaining balance could pay one estimate.

        Args:
            estimate_micro_usd: Conservative estimate in integer micro-USD.

        Returns:
            True when the estimate fits the remaining balance. A negative remaining balance covers
            nothing, so an over-cap ledger refuses every call.
        """
        return estimate_micro_usd <= self.remaining_micro_usd

    def require_budget(self) -> BudgetState:
        """Return the contract budget state or refuse because the cap is already exceeded.

        Returns:
            The consistent `BudgetState` for this account.

        Raises:
            BudgetRefusedFailure: With `BUDGET_EXCEEDED` when the recorded spend exceeds the cap, so
                no caller can proceed on a ledger that already broke the rule it enforces.
        """
        budget = self.budget
        if budget is None:
            raise BudgetRefusedFailure(
                limit_micro_usd=self.cap_micro_usd,
                spent_micro_usd=self.spent_micro_usd,
                estimate_micro_usd=0,
            )
        return budget

    def as_summary(self) -> dict[str, object]:
        """Render this account as the JSON object a developer report carries.

        Returns:
            The integer figures under stable key names, with no float, no key, no prompt and no
            provider text.
        """
        return {
            "cap_micro_usd": self.cap_micro_usd,
            "opening_charge_micro_usd": self.opening_charge_micro_usd,
            "over_cap": self.over_cap,
            "recorded_cost_micro_usd": self.recorded_cost_micro_usd,
            "records": self.records,
            "remaining_micro_usd": self.remaining_micro_usd,
            "spent_micro_usd": self.spent_micro_usd,
            "unknown_calls": self.unknown_calls,
            "unknown_charge_micro_usd": self.unknown_charge_micro_usd,
        }


class LiveBudgetGuard:
    """Install the spend ledger as the hard cap around one run of live model calls.

    One guard brackets one run: `reserve` before the first call, `before_call` as the gateway's
    `BudgetCheck` seam, `observe`/`record_usage` after each completion, and `finish` when the run is
    over. The guard holds the ledger seam and an in-process reservation; it never opens a
    transaction of its own and never holds one across a call, because the ledger's `append` is one
    short write and the provider request runs outside it.

    A reservation is a check on the ledger, not a durable hold: the schema records spend, not
    intent, so two processes that reserve at the same moment each compare against the same balance.
    The fresh per-attempt check narrows the gap to at most one extra call each, and the operator's
    live commands (`live-smoke`, the prompt-optimisation run) are sequential developer commands.

    Attributes:
        The scope, model, cap, call ceiling, opening balance and clock are constructor facts and are
        deliberately not exposed as mutable attributes.
    """

    def __init__(
        self,
        *,
        ledger: SpendLedger,
        scope: Scope,
        model: str,
        cap_micro_usd: int,
        ceiling: CallCeiling,
        opening: OpeningBalance = OPENING_BALANCE,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        """Bind one guard to a ledger, a scope and a conservative call envelope.

        Args:
            ledger: Storage seam the guard reads before a call and writes after it.
            scope: Authenticated owner, and the journey when the run is journey-bound.
            model: Provider model identifier recorded on every spend row for provenance.
            cap_micro_usd: Cap this run is checked against, in integer micro-USD.
            ceiling: Conservative token envelope of one call and the calls the run may make.
            opening: Spend that predates the ledger; the default is the recorded LIVE.01 balance.
            clock: Instant source for `recorded_at`, injectable so a test needs no wall clock.

        Raises:
            ValueError: If the cap is negative, the model is blank, or the opening charge alone
                exceeds the cap. A run that cannot even account for its opening balance has no
                remaining budget to decide with.
        """
        if cap_micro_usd < 0:
            raise ValueError("cap_micro_usd cannot be negative")
        if not model.strip():
            raise ValueError("model must be a non-empty provider model identifier")
        if opening.total_charge_micro_usd > cap_micro_usd:
            raise ValueError(
                "the opening balance already exceeds the configured cap, so no live call can be "
                "budgeted; record the spend honestly rather than lowering the cap below it"
            )
        self._ledger = ledger
        self._scope = scope
        self._model = model.strip()
        self._cap_micro_usd = cap_micro_usd
        self._ceiling = ceiling
        self._opening = opening
        self._clock = clock
        self._lock = Lock()
        self._reservation: Reservation | None = None
        self._checks = 0
        self._recorded: list[SpendRecord] = []

    @property
    def ceiling(self) -> CallCeiling:
        """Return the conservative call envelope this guard prices every decision from.

        Returns:
            The immutable ceiling the guard was constructed with.
        """
        return self._ceiling

    @property
    def reservation(self) -> Reservation | None:
        """Return the live reservation, or `None` when no run is reserved.

        Returns:
            The outstanding reservation a report can print, or `None`.
        """
        return self._reservation

    @property
    def checks(self) -> int:
        """Return how many per-attempt budget checks the guard has made.

        Returns:
            The check count, which is one per attempt the gateway made, retries included.
        """
        return self._checks

    @property
    def recorded(self) -> tuple[SpendRecord, ...]:
        """Return the spend records this run appended, oldest first.

        Returns:
            The records written by this guard, so a report names exactly what the run recorded.
        """
        return tuple(self._recorded)

    def account(self) -> LedgerAccount:
        """Read the ledger fresh and apply the opening and unknown-usage charges.

        Returns:
            The account for this guard's scope and cap. Every call reads it again, which is what
            makes an attempt's decision depend on the balance the ledger holds now.
        """
        with self._lock:
            return self._read_account()

    def reserve(self, run_id: RunId) -> Reservation:
        """Reserve the run's worst-case envelope, refusing before any call if it does not fit.

        Args:
            run_id: Operation run the reservation belongs to.

        Returns:
            The reservation, with the balance it was taken against.

        Raises:
            BudgetRefusedFailure: With `BUDGET_EXCEEDED` when the remaining balance cannot cover the
                envelope, so no call is made (D-20).
            ValueError: If this guard already holds a live reservation. Reserving twice would price
                one run's worst case twice, so the caller finishes the first reservation instead.
        """
        with self._lock:
            if self._reservation is not None:
                raise ValueError(
                    "this guard already holds a live reservation; finish the run before reserving "
                    "again so one run cannot hold two envelopes"
                )
            account = self._read_account()
            estimate = self._ceiling.estimate_micro_usd
            if not account.covers(estimate):
                raise BudgetRefusedFailure(
                    limit_micro_usd=account.cap_micro_usd,
                    spent_micro_usd=account.spent_micro_usd,
                    estimate_micro_usd=estimate,
                )
            reservation = Reservation(
                run_id=run_id,
                estimate_micro_usd=estimate,
                calls=self._ceiling.calls,
                budget_before=account.require_budget(),
            )
            self._reservation = reservation
            _LOGGER.info(
                "live_budget.reserve run_id=%s cap_micro_usd=%s spent_micro_usd=%s "
                "estimate_micro_usd=%s calls=%s",
                run_id,
                account.cap_micro_usd,
                account.spent_micro_usd,
                estimate,
                self._ceiling.calls,
            )
            return reservation

    def before_call(self) -> None:
        """Re-check the ledger immediately before one provider attempt (the `BudgetCheck` seam).

        The check is deliberately a fresh read: a retry after an attempt that may already have been
        billed must be decided on the balance the ledger holds after it, not on the balance read
        before the first attempt.

        Raises:
            UnreservedLiveCallFailure: With `POLICY_REJECTED` when no run is reserved, so a live
                call can never bypass the ledger.
            BudgetRefusedFailure: With `BUDGET_EXCEEDED` when the remaining balance cannot cover one
                more call at the per-call ceiling.
        """
        with self._lock:
            if self._reservation is None:
                raise UnreservedLiveCallFailure()
            account = self._read_account()
            per_call = self._ceiling.per_call_micro_usd
            if not account.covers(per_call):
                raise BudgetRefusedFailure(
                    limit_micro_usd=account.cap_micro_usd,
                    spent_micro_usd=account.spent_micro_usd,
                    estimate_micro_usd=per_call,
                )
            self._checks += 1

    def record_usage(
        self,
        *,
        input_tokens: int | None,
        output_tokens: int | None,
        cached_input_tokens: int | None = None,
        reported_cost: Decimal | None = None,
    ) -> SpendRecord:
        """Record one call's spend from the figures its provider supplied.

        The basis follows the figures rather than the caller's preference: a reported cost is
        `reported`, token counts without a cost are `estimated` at the published rates, and anything
        less than both counts is `unknown` with no invented figure. An unreported cached count is
        priced at the input rate, which overstates rather than understates the call.

        Args:
            input_tokens: Prompt tokens the provider reported, or `None`.
            output_tokens: Completion tokens the provider reported, or `None`.
            cached_input_tokens: Cached prompt tokens the provider reported, or `None` when it
                reported none.
            reported_cost: Provider-reported cost in US dollars, or `None` when it reported none.

        Returns:
            The appended record, so a caller's report names exactly what the ledger holds.

        Raises:
            UnreservedLiveCallFailure: With `POLICY_REJECTED` when no run is reserved, so a spend
                row can never appear outside the run that reserved it.
            RolewardError: Whatever the ledger raises; a ledger that cannot record spend must stop
                the operation rather than lose the charge.
        """
        with self._lock:
            if self._reservation is None:
                raise UnreservedLiveCallFailure()
            record = self._spend_record(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_input_tokens=cached_input_tokens,
                reported_cost=reported_cost,
            )
            self._ledger.append(self._scope, record)
            self._recorded.append(record)
            _LOGGER.info(
                "live_budget.recorded basis=%s cost_micro_usd=%s input_tokens=%s "
                "output_tokens=%s cached_input_tokens=%s",
                record.basis.value,
                "unknown" if record.cost_micro_usd is None else record.cost_micro_usd,
                "unknown" if record.input_tokens is None else record.input_tokens,
                "unknown" if record.output_tokens is None else record.output_tokens,
                "unknown" if record.cached_input_tokens is None else record.cached_input_tokens,
            )
            return record

    def record_unknown(self) -> SpendRecord:
        """Record one call whose usage the provider never reported (a possibly billed attempt).

        Returns:
            The appended `unknown` record. It carries no token count and no cost, and the ledger's
            balance charges its conservative ceiling instead, so an unreported call is never free.

        Raises:
            UnreservedLiveCallFailure: With `POLICY_REJECTED` when no run is reserved.
        """
        return self.record_usage(input_tokens=None, output_tokens=None)

    def observe(self, usage: ModelCallUsage) -> None:
        """Record one completion's usage; the signature the live gateway's `on_usage` expects.

        Args:
            usage: The provider's reported figures for one completion, cached tokens included.

        Raises:
            UnreservedLiveCallFailure: With `POLICY_REJECTED` when no run is reserved.
            RolewardError: Whatever the ledger raises.
        """
        self.record_usage(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cached_input_tokens=usage.cached_input_tokens,
            reported_cost=usage.cost,
        )

    def finish(self) -> tuple[SpendRecord, ...]:
        """Close the run's reservation and return every record it wrote.

        Returns:
            The spend records this guard appended, oldest first.

        Raises:
            ValueError: If no reservation is live, because finishing twice would report one run's
                spend as if it were closed twice.
        """
        with self._lock:
            if self._reservation is None:
                raise ValueError("this guard holds no live reservation to finish")
            self._reservation = None
            return tuple(self._recorded)

    def _read_account(self) -> LedgerAccount:
        """Read the ledger and apply the opening and unknown-usage charges.

        Returns:
            The account for this guard's scope and cap. It must be called with the lock held, so the
            read and the reservation it decides cannot interleave with another call in this process.
        """
        totals = self._ledger.totals(self._scope)
        unknown_charge = totals.unknown_calls * self._ceiling.per_call_micro_usd
        spent = (
            self._opening.total_charge_micro_usd + totals.recorded_cost_micro_usd + unknown_charge
        )
        return LedgerAccount(
            cap_micro_usd=self._cap_micro_usd,
            opening_charge_micro_usd=self._opening.total_charge_micro_usd,
            recorded_cost_micro_usd=totals.recorded_cost_micro_usd,
            records=totals.records,
            unknown_calls=totals.unknown_calls,
            unknown_charge_micro_usd=unknown_charge,
            spent_micro_usd=spent,
            remaining_micro_usd=self._cap_micro_usd - spent,
        )

    def _spend_record(
        self,
        *,
        input_tokens: int | None,
        output_tokens: int | None,
        cached_input_tokens: int | None,
        reported_cost: Decimal | None,
    ) -> SpendRecord:
        """Build the one record the supplied figures support, with no invented value.

        Args:
            input_tokens: Prompt tokens the provider reported, or `None`.
            output_tokens: Completion tokens the provider reported, or `None`.
            cached_input_tokens: Cached prompt tokens the provider reported, or `None`.
            reported_cost: Provider-reported cost in US dollars, or `None`.

        Returns:
            A `reported`, `estimated` or `unknown` record that satisfies its own basis invariant.

        Notes:
            The `unknown` branch is what T30 protects: it keeps the row's figures absent rather than
            storing a zero a later reader would sum as "this call was free".
        """
        recorded_at = self._clock()
        if reported_cost is not None:
            return SpendRecord(
                run_id=self._reserved_run_id(),
                model=self._model,
                basis=SpendBasis.REPORTED,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_input_tokens=cached_input_tokens,
                cost_micro_usd=reported_cost_micro_usd(reported_cost),
                recorded_at=recorded_at,
            )
        if input_tokens is not None and output_tokens is not None:
            return SpendRecord(
                run_id=self._reserved_run_id(),
                model=self._model,
                basis=SpendBasis.ESTIMATED,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_input_tokens=cached_input_tokens,
                cost_micro_usd=price_micro_usd(
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cached_input_tokens=0 if cached_input_tokens is None else cached_input_tokens,
                ),
                recorded_at=recorded_at,
            )
        return SpendRecord(
            run_id=self._reserved_run_id(),
            model=self._model,
            basis=SpendBasis.UNKNOWN,
            recorded_at=recorded_at,
        )

    def _reserved_run_id(self) -> RunId:
        """Return the reserved run identifier, which every record of this run names.

        Returns:
            The run identifier of the live reservation.

        Raises:
            UnreservedLiveCallFailure: With `POLICY_REJECTED` when no run is reserved. It is checked
                by the callers too; keeping it here makes the invariant impossible to bypass from a
                new recording path.
        """
        reservation = self._reservation
        if reservation is None:
            raise UnreservedLiveCallFailure()
        return reservation.run_id
