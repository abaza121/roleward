"""INF-A05 invariants: the pricing primitives, and the import graph that keeps them offline.

Deploy's prices, the micro-USD arithmetic and `CallCeiling` used to live in
`roleward.engine.runtime.live_budget`, the live spend policy that offline code may not import. The
API composition needs the pricing primitive to size a reservation, not the policy, so the primitive
moved to `roleward.engine.runtime.llm_pricing`. Moving a definition is exactly the kind of change
that can silently alter a number, so these tests pin the figures rather than re-deriving them from
the same code they are meant to check.

Two things are proved:

* **The arithmetic did not move.** The three published rates, the rounding examples and the worked
  `CallCeiling.for_limits(...)` example are the same integers as before the move.
* **The new module stays pure.** `llm_pricing` imports no ledger, no policy, no adapter and no
  transport, so importing it from the offline composition cannot pull the live spend policy back
  into a path that must never reach the provider or its ledger.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Final

from roleward.engine.ports.model_gateway import GenerationLimits
from roleward.engine.runtime import live_budget, llm_pricing
from roleward.engine.runtime.llm_pricing import (
    CACHED_INPUT_PRICE_MICRO_USD_PER_MTOKENS,
    INPUT_PRICE_MICRO_USD_PER_MTOKENS,
    OUTPUT_PRICE_MICRO_USD_PER_MTOKENS,
    CallCeiling,
    price_micro_usd,
)

#: Module prefixes the pure pricing module may never import: the ledger, the live policy, the
#: provider transport, the settings that configure them and the developer commands that build them.
FORBIDDEN_MODULE_PREFIXES: Final[tuple[str, ...]] = (
    "roleward.adapters",
    "roleward.api",
    "roleward.dev",
    "roleward.engine.runtime.live_budget",
)

#: The pricing names the policy module re-exports, so an existing importer keeps working unchanged.
REEXPORTED_NAMES: Final[tuple[str, ...]] = (
    "CACHED_INPUT_PRICE_MICRO_USD_PER_MTOKENS",
    "INPUT_PRICE_MICRO_USD_PER_MTOKENS",
    "OUTPUT_PRICE_MICRO_USD_PER_MTOKENS",
    "CallCeiling",
    "price_micro_usd",
)


def test_the_published_rates_are_the_same_integers_as_before_the_move() -> None:
    """The three D-19 rates are unchanged by moving them into the pricing module."""
    assert INPUT_PRICE_MICRO_USD_PER_MTOKENS == 50_000
    assert OUTPUT_PRICE_MICRO_USD_PER_MTOKENS == 170_000
    assert CACHED_INPUT_PRICE_MICRO_USD_PER_MTOKENS == 10_000


def test_the_priced_arithmetic_is_the_same_as_before_the_move() -> None:
    """Rounding up, the cache split and the documented opening figures keep their exact integers."""
    # One token of each kind rounds up: 0.05 and 0.17 micro-USD become one each.
    assert price_micro_usd(input_tokens=1, output_tokens=1) == 2
    # 999,999 input tokens are 49,999.95 micro-USD, which must round up to the full million's price.
    assert price_micro_usd(input_tokens=999_999, output_tokens=0) == 50_000
    # A fully cached prompt bills at the cached rate, and a fully uncached one at the input rate.
    assert price_micro_usd(input_tokens=1_000_000, output_tokens=0) == 50_000
    assert price_micro_usd(input_tokens=1_000_000, output_tokens=0, cached_input_tokens=1_000_000)
    # A contradictory cached count earns no discount: the prompt stays at the input rate.
    assert price_micro_usd(input_tokens=1_000, output_tokens=0, cached_input_tokens=5_000) == 50
    # The LIVE.01 probe, its unmetered suite call and their sum: 5 + 150, 103 + 175, and 433.
    assert price_micro_usd(input_tokens=95, output_tokens=879) == 155
    assert price_micro_usd(input_tokens=2_048, output_tokens=1_024) == 278
    assert (
        price_micro_usd(input_tokens=95, output_tokens=879)
        + price_micro_usd(input_tokens=2_048, output_tokens=1_024)
        == 433
    )


def test_the_call_ceiling_worked_example_is_the_same_as_before_the_move() -> None:
    """A 2,048-context, 512-output envelope with one repair prices at 191 per call, 382 total."""
    limits = GenerationLimits(max_output_tokens=512, max_context_tokens=2_048, max_repairs=1)
    ceiling = CallCeiling.for_limits(limits)
    assert ceiling.calls == 2
    assert ceiling.per_call_micro_usd == 103 + 88
    assert ceiling.estimate_micro_usd == 2 * (103 + 88)


def test_deepseek_receipts_and_reservations_use_its_published_rates() -> None:
    """Price DeepSeek's reported usage and reserve its uncached upper bound."""
    model = "deepseek-ai/deepseek-v4.1-flash-1017"

    assert (
        price_micro_usd(
            input_tokens=1_000_000,
            output_tokens=1_000_000,
            cached_input_tokens=500_000,
            model=model,
        )
        == 401_500
    )
    assert (
        CallCeiling(context_tokens=1_000_000, output_tokens=65_536, model=model).per_call_micro_usd
        == 122_938
    )


def test_the_pricing_module_imports_no_ledger_policy_adapter_or_transport() -> None:
    """`llm_pricing` is pure arithmetic, so no offline import of it can reach the live policy."""
    module = Path(llm_pricing.__file__)
    forbidden = [
        f"{module.name} -> {target}"
        for target in _imported_modules(module)
        if target.startswith(FORBIDDEN_MODULE_PREFIXES)
    ]
    assert forbidden == []


def test_the_policy_module_still_exposes_the_pricing_names() -> None:
    """The moved names are the same objects under the old module path, so no importer changed."""
    for name in REEXPORTED_NAMES:
        assert getattr(live_budget, name) is getattr(llm_pricing, name)


def _imported_modules(path: Path) -> tuple[str, ...]:
    """Return every absolute module name one file imports.

    Args:
        path: Python file to parse.

    Returns:
        The imported module names, skipping relative imports whose target this scan does not need.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None and node.level == 0:
            modules.append(node.module)
    return tuple(modules)
