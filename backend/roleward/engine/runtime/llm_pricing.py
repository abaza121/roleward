"""Deploy's published token prices and the conservative call envelope priced from them.

ADR-013/D-20 fix the live-model cap at $30 and the published prices at $0.05 per million input
tokens, $0.17 per million output tokens and $0.01 per million cached input tokens. Turning a token
count into integer micro-USD, and turning a caller's `GenerationLimits` into the worst-case cost of
one call, is pure arithmetic; it belongs to no policy, no storage and no transport.

This module is exactly that arithmetic, and it is separate from
`roleward.engine.runtime.live_budget` so the offline composition can size a reservation without
importing the live spend policy: the API needs the ceiling primitive, not the ledger. The
dependency points one way. `live_budget` imports these names and re-exposes them unchanged, while
nothing here may import `live_budget`, a ledger adapter or a provider transport — the offline import
graph must stay free of the live policy (INF-A05).

Two rules shape it.

**Money is integer micro-USD.** A price is an integer number of micro-USD per one million tokens, so
pricing a token count is exact integer arithmetic. Every fractional micro-USD rounds *up* — an
estimate that rounded down would be a call the remaining budget could not actually pay for, and a
charge that rounded down would understate what the owner spent. Nothing here compares, stores or
reports a float.

**Price the worst case, not the expected case.** `CallCeiling` prices the caller's token ceilings
and every call the run may make, one attempt plus the repairs `GenerationLimits` permits. It assumes
no cache discount, so the envelope can only overstate what a call may bill, never understate it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from roleward.engine.contracts.live import micro_usd_for_tokens
from roleward.engine.ports.model_gateway import GenerationLimits

#: Published input price in micro-USD per one million tokens (ADR-013: $0.05 per million).
INPUT_PRICE_MICRO_USD_PER_MTOKENS: Final[int] = 50_000

#: Published output price in micro-USD per one million tokens (ADR-013: $0.17 per million).
OUTPUT_PRICE_MICRO_USD_PER_MTOKENS: Final[int] = 170_000

#: Published cached-input price in micro-USD per one million tokens (ADR-013: $0.01 per million).
CACHED_INPUT_PRICE_MICRO_USD_PER_MTOKENS: Final[int] = 10_000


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
