"""LIVE.02 invariants: Deploy's prices, the pre-call reserve and the $30 ledger's refusals.

The acceptance suite for this card is offline by construction. The provider is an in-memory
`httpx.MockTransport` double that answers the capability probe and a scripted generation, the ledger
is a real migrated SQLite file, and every instant comes from a fixed clock, so no socket is opened,
no provider account is touched, no key is needed and two runs produce the same figures.

What these tests prove, and why each one matters to a hard cap:

* **The arithmetic.** Money is integer micro-USD. A price is integer micro-USD per million tokens,
  each fractional component rounds *up*, and a cached prompt token is priced below an uncached one.
  Rounding down anywhere would let a call cost more than the reservation that admitted it.
* **The opening balance.** LIVE.01's probe and its live suite spent money before this ledger
  existed, so the ledger cannot start at zero. It starts from 155 micro-USD of measured probe usage
  plus a 278 micro-USD conservative charge for the unmetered suite call, which is unknown rather
  than free.
* **The reserve and the refusal.** A run reserves its worst-case envelope before the first call and
  is refused with `BUDGET_EXCEEDED` — and writes nothing, not even an owner row — when the remaining
  balance cannot cover it.
* **Unknown usage.** A provider that reports nothing produces an `unknown` row with no invented
  figure, and the balance charges its conservative ceiling instead of zero.
* **The retry rule.** A retry after an attempt that may already have been billed happens only after
  a fresh ledger read, one budget check per attempt.
* **The report.** `live-smoke`'s report carries integer money and closed codes, and neither the
  synthetic credential nor the prompt text appears in it.
"""

from __future__ import annotations

import ast
import json
import logging
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, func, insert, select

from roleward.adapters.persistence.spend import SqliteSpendLedger, ensure_ledger_run
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    OPERATION_RUNS,
    OWNERS,
    SPEND_LEDGER,
)
from roleward.api.settings import LlmMode, Settings
from roleward.dev import cli as dev_cli
from roleward.dev import live as dev_live
from roleward.dev.live import (
    LiveSmokeConfig,
    LiveSmokeProposal,
    SmokeOutcome,
    run_live_smoke,
    write_report,
)
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.live import SpendBasis, SpendRecord
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.model_gateway import GenerationLimits
from roleward.engine.runtime.errors import BudgetFailure, RolewardError
from roleward.engine.runtime.live_budget import (
    CACHED_INPUT_PRICE_MICRO_USD_PER_MTOKENS,
    INPUT_PRICE_MICRO_USD_PER_MTOKENS,
    LIVE_BUDGET_CAP_MICRO_USD,
    LIVE_BUDGET_CAP_USD,
    OPENING_BALANCE,
    OUTPUT_PRICE_MICRO_USD_PER_MTOKENS,
    CallCeiling,
    LiveBudgetGuard,
    UnreservedLiveCallFailure,
    price_micro_usd,
    reported_cost_micro_usd,
)

#: Owner the ledger cases are charged to.
OWNER: Final[str] = "owner:budget-ledger"

#: A second owner, used to prove the totals are per principal and the cap is the owner's.
OTHER_OWNER: Final[str] = "owner:budget-ledger-other"

#: Synthetic model identifier; it names no real deployment.
MODEL: Final[str] = "synthetic/model-v1"

#: Synthetic endpoint and credential; the credential is planted so a report can be checked for it.
BASE_URL: Final[str] = "https://deploy.test/api/v1"
CREDENTIAL: Final[str] = "synthetic-credential-not-a-real-key"

#: Literal instant; no test reads the wall clock.
CLOCK: Final[datetime] = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)

#: Run identifiers, written literally so no fixture mints one.
RUN_A: Final[RunId] = "run:0190f3a0-0000-7000-8000-0000000000a1"
RUN_B: Final[RunId] = "run:0190f3a0-0000-7000-8000-0000000000b2"

#: The operation name the seeded developer runs record.
OPERATION: Final[str] = "live_smoke"

#: Usage one mocked probe completion reports: small, deterministic and synthetic.
PROBE_USAGE: Final[Mapping[str, object]] = {"prompt_tokens": 25, "completion_tokens": 147}

#: Usage one mocked generation reports, including cached prompt tokens.
GENERATION_USAGE: Final[Mapping[str, object]] = {
    "prompt_tokens": 41,
    "completion_tokens": 12,
    "prompt_tokens_details": {"cached_tokens": 9},
}

#: Probe completions the double answers, so an expected aggregate is an arithmetic fact.
PROBE_COMPLETIONS: Final[int] = 5


def _clock() -> datetime:
    """Return the fixed instant every ledger case records.

    Returns:
        The module's one literal timestamp.
    """
    return CLOCK


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Yield a production-shaped engine over this test's migrated database.

    Args:
        migrated_db_path: Per-test copy of the session's migrated database.

    Yields:
        The engine. Disposal checkpoints the WAL and releases the file handle.
    """
    built = create_sqlite_engine(migrated_db_path)
    try:
        yield built
    finally:
        built.dispose()


@pytest.fixture()
def database_path(migrated_db_path: Path) -> Path:
    """Return this test's migrated database file for the developer command.

    Args:
        migrated_db_path: Per-test copy of the session's migrated database.

    Returns:
        The path `run_live_smoke` opens its own engine over.
    """
    return migrated_db_path


def _scope(owner_id: str = OWNER) -> Scope:
    """Build the owner-scoped authorisation value a ledger case belongs to.

    Args:
        owner_id: Principal the scope names.

    Returns:
        An owner-scoped `Scope` with no journey.
    """
    return Scope(owner_id=owner_id, journey_id=None)


def _seed_ledger_run(
    engine: Engine, *, run_id: RunId = RUN_A, owner_id: str = OWNER, operation: str = OPERATION
) -> None:
    """Seed the owner and run rows a spend record's foreign keys require.

    Args:
        engine: This test's engine.
        run_id: Run identifier the spend rows name.
        owner_id: Principal the rows belong to.
        operation: Operation name recorded on the run.
    """
    ensure_ledger_run(
        engine,
        scope=_scope(owner_id),
        run_id=run_id,
        operation=operation,
        started_at=CLOCK,
    )


def _record(
    *,
    basis: SpendBasis,
    cost_micro_usd: int | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    run_id: RunId = RUN_A,
) -> SpendRecord:
    """Build one spend record for a ledger case.

    Args:
        basis: How the figures were obtained.
        cost_micro_usd: Integer cost, or `None` for an unknown row.
        input_tokens: Prompt tokens, when the basis carries them.
        output_tokens: Completion tokens, when the basis carries them.
        run_id: Run the record names.

    Returns:
        The validated contract record.
    """
    return SpendRecord(
        run_id=run_id,
        model=MODEL,
        basis=basis,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_micro_usd=cost_micro_usd,
        recorded_at=CLOCK,
    )


def _smoke_ceiling() -> CallCeiling:
    """Return the envelope `live-smoke` reserves, priced the way the command prices it.

    Returns:
        The ceiling over the probe's bounded calls plus the smoke's single generation.
    """
    return CallCeiling(
        context_tokens=dev_live.SMOKE_CONTEXT_TOKENS,
        output_tokens=dev_live.SMOKE_OUTPUT_TOKENS,
        calls=dev_live.SMOKE_PROBE_CALLS + dev_live.SMOKE_GENERATION_CALLS,
    )


def _guard(
    engine: Engine,
    *,
    cap_micro_usd: int = LIVE_BUDGET_CAP_MICRO_USD,
    owner_id: str = OWNER,
    ceiling: CallCeiling | None = None,
) -> LiveBudgetGuard:
    """Build a guard over this test's ledger with a fixed clock.

    Args:
        engine: This test's engine.
        cap_micro_usd: Cap the guard checks against.
        owner_id: Principal the ledger rows are scoped to.
        ceiling: Call envelope, defaulting to the smoke's.

    Returns:
        The guard, ready to reserve.
    """
    return LiveBudgetGuard(
        ledger=SqliteSpendLedger(engine),
        scope=_scope(owner_id),
        model=MODEL,
        cap_micro_usd=cap_micro_usd,
        ceiling=_smoke_ceiling() if ceiling is None else ceiling,
        clock=_clock,
    )


def _row_count(engine: Engine, owner_id: str = OWNER) -> int:
    """Count the spend rows one owner holds.

    Args:
        engine: This test's engine.
        owner_id: Principal whose rows are counted.

    Returns:
        The row count.
    """
    with engine.connect() as connection:
        counted = connection.execute(
            select(func.count(SPEND_LEDGER.c.ledger_seq)).where(SPEND_LEDGER.c.owner_id == owner_id)
        ).scalar_one()
    return int(counted)


# --------------------------------------------------------------------------------------------------
# The arithmetic: integer micro-USD, prices per million tokens, rounding up.
# --------------------------------------------------------------------------------------------------


def test_the_published_prices_are_integer_micro_usd_per_million_tokens() -> None:
    """The three prices are the D-19 figures, in the ledger's integer unit."""
    assert INPUT_PRICE_MICRO_USD_PER_MTOKENS == 50_000
    assert OUTPUT_PRICE_MICRO_USD_PER_MTOKENS == 170_000
    assert CACHED_INPUT_PRICE_MICRO_USD_PER_MTOKENS == 10_000
    assert LIVE_BUDGET_CAP_USD == Decimal("30")
    assert LIVE_BUDGET_CAP_MICRO_USD == 30_000_000


def test_one_million_tokens_price_at_the_published_rate() -> None:
    """A full million tokens costs exactly the published rate, with no rounding."""
    assert price_micro_usd(input_tokens=1_000_000, output_tokens=0) == 50_000
    assert price_micro_usd(input_tokens=0, output_tokens=1_000_000) == 170_000
    assert price_micro_usd(input_tokens=0, output_tokens=0, cached_input_tokens=0) == 0


def test_a_fractional_micro_usd_rounds_up_rather_than_down() -> None:
    """One token of each kind rounds up, so a reservation never understates a call."""
    # 1 input token is 0.05 micro-USD and 1 output token is 0.17; both round up to one each.
    assert price_micro_usd(input_tokens=1, output_tokens=1) == 2
    # 999,999 input tokens are 49,999.95 micro-USD, which rounds up to 50,000 rather than down.
    assert price_micro_usd(input_tokens=999_999, output_tokens=0) == 50_000


def test_a_cached_prompt_token_costs_less_than_an_uncached_one() -> None:
    """Cached prompt tokens are priced at the cached rate, the rest of the prompt at input rate."""
    uncached = price_micro_usd(input_tokens=1_000_000, output_tokens=0)
    cached = price_micro_usd(input_tokens=1_000_000, output_tokens=0, cached_input_tokens=1_000_000)
    assert uncached == 50_000
    assert cached == 10_000
    half_cached = price_micro_usd(
        input_tokens=1_000_000, output_tokens=0, cached_input_tokens=500_000
    )
    assert half_cached == 25_000 + 5_000


def test_a_contradictory_cached_count_earns_no_discount() -> None:
    """A cached count above the prompt count is priced at the input rate, never below it."""
    contradictory = price_micro_usd(input_tokens=1_000, output_tokens=0, cached_input_tokens=5_000)
    assert contradictory == price_micro_usd(input_tokens=1_000, output_tokens=0)


def test_a_reported_provider_cost_converts_up_to_whole_micro_usd() -> None:
    """A provider-reported dollar cost becomes integer micro-USD, rounding up."""
    assert reported_cost_micro_usd(Decimal("0.000001")) == 1
    assert reported_cost_micro_usd(Decimal("0.0000001")) == 1
    assert reported_cost_micro_usd(Decimal("1.5")) == 1_500_000
    with pytest.raises(ValueError):
        reported_cost_micro_usd(Decimal("-1"))


def test_the_call_ceiling_covers_every_permitted_repair() -> None:
    """The envelope prices the first attempt and each repair the limits allow."""
    limits = GenerationLimits(max_output_tokens=512, max_context_tokens=2_048, max_repairs=1)
    ceiling = CallCeiling.for_limits(limits)
    assert ceiling.calls == 2
    assert ceiling.per_call_micro_usd == 103 + 88
    assert ceiling.estimate_micro_usd == 2 * (103 + 88)


# --------------------------------------------------------------------------------------------------
# The opening balance: the LIVE.01 probe and its unmetered suite are not zero.
# --------------------------------------------------------------------------------------------------


def test_the_opening_balance_prices_the_measured_probe_at_the_published_rates() -> None:
    """The probe's 95 prompt and 879 completion tokens cost 5 + 150 = 155 micro-USD."""
    assert OPENING_BALANCE.probe_input_tokens == 95
    assert OPENING_BALANCE.probe_output_tokens == 879
    assert OPENING_BALANCE.probe_cost_micro_usd == 155


def test_the_opening_balance_charges_the_unmetered_suite_call_rather_than_zero() -> None:
    """The suite's one unmetered call is charged at its own ceiling: 103 + 175 = 278 micro-USD."""
    assert OPENING_BALANCE.unmetered_calls == 1
    assert OPENING_BALANCE.unmetered_charge_micro_usd == 278
    assert OPENING_BALANCE.unmetered_charge_micro_usd == price_micro_usd(
        input_tokens=2_048, output_tokens=1_024
    )
    assert OPENING_BALANCE.total_charge_micro_usd == 433


def test_the_opening_balance_leaves_the_remaining_budget_honest() -> None:
    """The $30 cap minus the 433 micro-USD opening charge is the starting balance."""
    assert LIVE_BUDGET_CAP_MICRO_USD - OPENING_BALANCE.total_charge_micro_usd == 29_999_567


# --------------------------------------------------------------------------------------------------
# The ledger adapter: owner-wide totals, scope-filtered writes and unknown rows.
# --------------------------------------------------------------------------------------------------


def test_recorded_costs_and_unknown_calls_are_totalled_separately(engine: Engine) -> None:
    """The totals expose recorded cost and the count of unknown rows, never a merged zero."""
    _seed_ledger_run(engine)
    _seed_ledger_run(engine, run_id=RUN_B)
    ledger = SqliteSpendLedger(engine)
    ledger.append(
        _scope(),
        _record(basis=SpendBasis.ESTIMATED, cost_micro_usd=155, input_tokens=95, output_tokens=879),
    )
    ledger.append(_scope(), _record(basis=SpendBasis.UNKNOWN, run_id=RUN_B))

    totals = ledger.totals(_scope())
    assert totals.records == 2
    assert totals.recorded_cost_micro_usd == 155
    assert totals.unknown_calls == 1


def test_ledger_totals_are_owner_wide_and_count_no_other_owner(engine: Engine) -> None:
    """One owner's cap counts that owner's rows on every journey, and no foreign row at all."""
    _seed_ledger_run(engine)
    _seed_ledger_run(engine, run_id=RUN_B, owner_id=OTHER_OWNER)
    ledger = SqliteSpendLedger(engine)
    ledger.append(
        _scope(),
        _record(basis=SpendBasis.ESTIMATED, cost_micro_usd=155, input_tokens=95, output_tokens=879),
    )
    ledger.append(
        _scope(OTHER_OWNER),
        _record(
            basis=SpendBasis.ESTIMATED,
            cost_micro_usd=7_000,
            input_tokens=95,
            output_tokens=879,
            run_id=RUN_B,
        ),
    )

    assert ledger.totals(_scope()).recorded_cost_micro_usd == 155
    assert ledger.totals(_scope(OTHER_OWNER)).recorded_cost_micro_usd == 7_000


def test_a_spend_row_for_another_owners_run_is_refused(engine: Engine) -> None:
    """A record naming a foreign run is refused as the identical not-found, and writes nothing."""
    _seed_ledger_run(engine, owner_id=OTHER_OWNER)
    ledger = SqliteSpendLedger(engine)

    with pytest.raises(RolewardError) as caught:
        ledger.append(
            _scope(),
            _record(basis=SpendBasis.ESTIMATED, cost_micro_usd=1, input_tokens=1, output_tokens=1),
        )

    assert caught.value.code is ErrorCode.NOT_FOUND
    assert _row_count(engine) == 0


def test_a_ledger_read_refuses_a_priced_row_without_a_cost(engine: Engine) -> None:
    """A priced row without a cost cannot be totalled, so the read is refused, not zeroed."""
    _seed_ledger_run(engine)
    with engine.connect() as connection:
        connection.execute(
            insert(SPEND_LEDGER).values(
                owner_id=OWNER,
                journey_id=None,
                run_id=RUN_A,
                model=MODEL,
                basis=SpendBasis.ESTIMATED.value,
                input_tokens=1,
                output_tokens=1,
                cost_micro_usd=None,
                recorded_at=CLOCK.isoformat(),
            )
        )
        connection.commit()

    with pytest.raises(RolewardError) as caught:
        SqliteSpendLedger(engine).totals(_scope())
    assert caught.value.code is ErrorCode.INVALID_DOCUMENT


# --------------------------------------------------------------------------------------------------
# The reserve: a worst-case envelope before the first call, and a refusal that writes nothing.
# --------------------------------------------------------------------------------------------------


def test_the_account_charges_the_opening_balance_and_every_unknown_row(engine: Engine) -> None:
    """The account is opening charge plus recorded cost plus the unknown rows' ceiling charge."""
    _seed_ledger_run(engine)
    guard = _guard(engine)
    guard.reserve(RUN_A)
    guard.record_usage(input_tokens=95, output_tokens=879)
    guard.record_unknown()

    account = guard.account()
    per_call = _smoke_ceiling().per_call_micro_usd
    assert account.opening_charge_micro_usd == 433
    assert account.recorded_cost_micro_usd == 155
    assert account.unknown_calls == 1
    assert account.unknown_charge_micro_usd == per_call
    assert account.spent_micro_usd == 433 + 155 + per_call
    assert account.budget is not None
    assert account.budget.remaining_micro_usd == LIVE_BUDGET_CAP_MICRO_USD - account.spent_micro_usd


def test_a_reservation_is_refused_when_the_balance_cannot_cover_the_envelope(
    engine: Engine,
) -> None:
    """A remaining balance below the worst-case estimate refuses with BUDGET_EXCEEDED."""
    estimate = _smoke_ceiling().estimate_micro_usd
    # One micro-USD short of the opening charge plus the envelope, so the reservation cannot fit.
    cap = OPENING_BALANCE.total_charge_micro_usd + estimate - 1
    guard = _guard(engine, cap_micro_usd=cap)

    with pytest.raises(BudgetFailure) as caught:
        guard.reserve(RUN_A)

    assert caught.value.code is ErrorCode.BUDGET_EXCEEDED
    assert caught.value.details["limit"] == cap
    assert caught.value.details["usage"] == OPENING_BALANCE.total_charge_micro_usd
    assert guard.reservation is None
    assert _row_count(engine) == 0


def test_a_live_call_without_a_reservation_is_refused_before_the_provider(
    engine: Engine,
) -> None:
    """A guard's check refuses a call no run reserved, with POLICY_REJECTED."""
    guard = _guard(engine)
    with pytest.raises(UnreservedLiveCallFailure) as caught:
        guard.before_call()
    assert caught.value.code is ErrorCode.POLICY_REJECTED

    with pytest.raises(UnreservedLiveCallFailure):
        guard.record_unknown()


def test_a_finished_reservation_refuses_the_next_call(engine: Engine) -> None:
    """Closing a reservation ends its envelope, so no further call is checked through it."""
    guard = _guard(engine)
    guard.reserve(RUN_A)
    guard.finish()
    with pytest.raises(UnreservedLiveCallFailure):
        guard.before_call()


# --------------------------------------------------------------------------------------------------
# The smoke command: reserve, probe, one generation, a report without key or prompt text.
# --------------------------------------------------------------------------------------------------


class ProviderDouble:
    """In-memory Deploy transport answering the capability probe and a scripted generation.

    A probe request is recognised by its messages: it carries no `system` message. A generation
    request starts with one, so the two are told apart by the request shape rather than by call
    order, and one test can script a failure followed by a success without tracking the probe.
    """

    def __init__(
        self,
        *,
        generation: Sequence[httpx.Response] | None = None,
        generation_error: Exception | None = None,
    ) -> None:
        """Configure the synthetic provider's scripted answers.

        Args:
            generation: Scripted generation responses, consumed in order. A default valid answer is
                used when this is omitted.
            generation_error: Transport failure raised for a generation request instead of an
                answer.
        """
        self.requests: list[httpx.Request] = []
        self._generation = list(generation or [])
        self._generation_error = generation_error

    def handler(self, request: httpx.Request) -> httpx.Response:
        """Answer one request as the synthetic provider.

        Args:
            request: Request the gateway sent.

        Returns:
            The synthetic response.

        Raises:
            Exception: The configured generation transport failure, when one is set.
        """
        self.requests.append(request)
        body = _request_body(request)
        if _is_generation(body):
            return self._generation_response()
        return _probe_response(body)

    def generation_requests(self) -> list[httpx.Request]:
        """Return the recorded generation requests, in order.

        Returns:
            Every request whose messages start with a `system` message.
        """
        return [request for request in self.requests if _is_generation(_request_body(request))]

    def _generation_response(self) -> httpx.Response:
        """Answer one generation request from the scripted queue.

        Returns:
            The next scripted response, or a default valid answer on its usage report.

        Raises:
            Exception: The configured transport failure, when one is set.
        """
        if self._generation_error is not None:
            raise self._generation_error
        if not self._generation:
            return _completion('{"value": "ok"}', GENERATION_USAGE)
        return self._generation.pop(0)


def _request_body(request: httpx.Request) -> Mapping[str, object]:
    """Decode one request body.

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
    return cast("Mapping[str, object]", decoded)


def _roles(body: Mapping[str, object]) -> list[str]:
    """Return the role of every message in one request body.

    Args:
        body: Decoded Chat Completions body.

    Returns:
        One role per message, in request order.
    """
    messages = body.get("messages")
    if not isinstance(messages, list):
        raise AssertionError("a live request body must carry a messages list")
    roles: list[str] = []
    for item in cast("list[object]", messages):
        if not isinstance(item, dict):
            raise AssertionError("a live request message must be a JSON object")
        role = cast("Mapping[str, object]", item).get("role")
        roles.append(role if isinstance(role, str) else "")
    return roles


def _is_generation(body: Mapping[str, object]) -> bool:
    """Report whether one request is the smoke's generation rather than a probe call.

    Args:
        body: Decoded Chat Completions body.

    Returns:
        True when the first message has the `system` role, which only a generation sends.
    """
    roles = _roles(body)
    return bool(roles) and roles[0] == "system"


def _completion(content: str, usage: Mapping[str, object] | None) -> httpx.Response:
    """Build one synthetic Chat Completions response.

    Args:
        content: Assistant content; synthetic text only.
        usage: Usage object to report, or `None` for a completion that reports no usage at all.

    Returns:
        A 200 response with the OpenAI-compatible envelope shape.
    """
    body: dict[str, object] = {
        "id": "chatcmpl-synthetic",
        "object": "chat.completion",
        "model": MODEL,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
    }
    if usage is not None:
        body["usage"] = dict(usage)
    return httpx.Response(200, json=body)


def _stream() -> httpx.Response:
    """Build one synthetic Server-Sent Events stream carrying a usage chunk.

    Returns:
        A 200 event-stream response terminated by the documented `[DONE]` sentinel.
    """
    chunks: list[dict[str, object]] = [
        {
            "id": "chatcmpl-synthetic",
            "object": "chat.completion.chunk",
            "model": MODEL,
            "choices": [{"index": 0, "delta": {"content": "ok"}, "finish_reason": None}],
        },
        {
            "id": "chatcmpl-synthetic",
            "object": "chat.completion.chunk",
            "model": MODEL,
            "choices": [],
            "usage": dict(PROBE_USAGE),
        },
    ]
    events = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
    return httpx.Response(
        200,
        content=f"{events}data: [DONE]\n\n".encode(),
        headers={"content-type": "text/event-stream"},
    )


def _probe_response(body: Mapping[str, object]) -> httpx.Response:
    """Answer one capability probe request, accepting every optional feature.

    Args:
        body: Decoded probe request.

    Returns:
        A completion or stream that accepts the feature the probe asked about.
    """
    if body.get("stream") is True:
        return _stream()
    return _completion('{"ok": true}', PROBE_USAGE)


def _config(max_retries: int = 1) -> LiveSmokeConfig:
    """Build the live provider facts one smoke case uses.

    Args:
        max_retries: Transport retries the adapter may make.

    Returns:
        The configuration with the synthetic credential held as `SecretStr`.
    """
    return LiveSmokeConfig(
        base_url=BASE_URL,
        model=MODEL,
        api_key=SecretStr(CREDENTIAL),
        timeout_seconds=5,
        max_retries=max_retries,
    )


def test_the_smoke_completes_and_records_the_probe_and_the_generation(
    database_path: Path,
) -> None:
    """A mocked provider yields one complete smoke whose ledger rows are the probe and the call."""
    provider = ProviderDouble()
    report = run_live_smoke(
        database_path,
        config=_config(),
        budget_usd=LIVE_BUDGET_CAP_USD,
        transport=httpx.MockTransport(provider.handler),
        clock=_clock,
    )

    assert report.outcome is SmokeOutcome.COMPLETE
    assert report.result is not None
    assert report.result.status is OperationStatus.COMPLETE
    assert report.error_code is None
    assert report.budget_checks == len(provider.requests)
    assert len(provider.generation_requests()) == 1
    # The generation reported tokens but no cost, so its row is an estimate at the published rates.
    assert report.result.spend.basis is SpendBasis.ESTIMATED
    assert report.result.spend.cost_micro_usd == price_micro_usd(
        input_tokens=41, output_tokens=12, cached_input_tokens=9
    )
    # One estimated probe row plus the generation's row, and the opening charge on top.
    assert report.ledger.records == 2
    assert report.ledger.opening_charge_micro_usd == 433
    assert report.ledger.recorded_cost_micro_usd > 0
    assert report.ledger.remaining_micro_usd == LIVE_BUDGET_CAP_MICRO_USD - (
        report.ledger.spent_micro_usd
    )
    assert report.reserve_micro_usd == _smoke_ceiling().estimate_micro_usd


def test_the_smoke_report_carries_no_credential_and_no_prompt_text(
    database_path: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The logged record and the report file contain neither the key nor the prompt text."""
    provider = ProviderDouble()
    with caplog.at_level(logging.INFO):
        report = run_live_smoke(
            database_path,
            config=_config(),
            budget_usd=LIVE_BUDGET_CAP_USD,
            transport=httpx.MockTransport(provider.handler),
            clock=_clock,
        )
    destination = tmp_path / "report.json"
    write_report(report, destination)
    rendered = destination.read_text(encoding="utf-8")
    logged = "\n".join(
        record.getMessage() for record in caplog.records if record.name.startswith("roleward")
    )

    prompt_line = dev_live.SMOKE_PROMPT.splitlines()[0]
    for text in (rendered, logged):
        assert CREDENTIAL not in text
        assert prompt_line not in text
        assert dev_live.SMOKE_CONTEXT not in text
    assert BASE_URL not in rendered
    assert BASE_URL not in logged
    assert json.loads(rendered)["status"] == SmokeOutcome.COMPLETE.value


def test_the_report_states_every_money_figure_as_integer_micro_usd(database_path: Path) -> None:
    """No report figure is a float: every money value in the summary is a whole integer."""
    report = run_live_smoke(
        database_path,
        config=_config(),
        budget_usd=Decimal("30"),
        transport=httpx.MockTransport(ProviderDouble().handler),
        clock=_clock,
    )
    summary = report.as_summary()

    assert isinstance(summary["budget_usd"], str)
    ledger = cast("Mapping[str, object]", summary["ledger"])
    for key, value in ledger.items():
        if key.endswith("_micro_usd") or key in {"records", "unknown_calls"}:
            assert isinstance(value, int) and not isinstance(value, bool)
    assert json.loads(json.dumps(summary)) == summary


def test_the_smoke_refuses_before_any_call_and_writes_nothing(database_path: Path) -> None:
    """A budget the envelope cannot fit is refused with BUDGET_EXCEEDED and no row is written."""
    provider = ProviderDouble()
    # 1,000 micro-USD covers the 433 opening charge but not the 1,337 micro-USD envelope.
    report = run_live_smoke(
        database_path,
        config=_config(),
        budget_usd=Decimal("0.001"),
        transport=httpx.MockTransport(provider.handler),
        clock=_clock,
    )

    assert report.outcome is SmokeOutcome.REFUSED
    assert report.error_code is ErrorCode.BUDGET_EXCEEDED
    assert report.result is None
    assert report.reserve_micro_usd == _smoke_ceiling().estimate_micro_usd
    assert provider.requests == []
    engine = create_sqlite_engine(database_path)
    try:
        assert _row_count(engine, dev_live.SMOKE_OWNER) == 0
        with engine.connect() as connection:
            owners = connection.execute(
                select(func.count(OWNERS.c.owner_id)).where(
                    OWNERS.c.owner_id == dev_live.SMOKE_OWNER
                )
            ).scalar_one()
            runs = connection.execute(
                select(func.count(OPERATION_RUNS.c.run_id)).where(
                    OPERATION_RUNS.c.run_id == dev_live.SMOKE_RUN_ID
                )
            ).scalar_one()
        assert int(owners) == 0
        assert int(runs) == 0
    finally:
        engine.dispose()


def test_a_budget_above_the_owner_cap_is_refused(database_path: Path) -> None:
    """D-20 makes the $30 cap the owner's, so the command refuses a larger flag."""
    with pytest.raises(ValueError) as caught:
        run_live_smoke(
            database_path,
            config=_config(),
            budget_usd=Decimal("30.000001"),
            transport=httpx.MockTransport(ProviderDouble().handler),
            clock=_clock,
        )
    assert "live cap" in str(caught.value)


def test_a_provider_failure_after_a_billed_attempt_records_unknown_usage(
    database_path: Path,
) -> None:
    """A timeout that may already have been billed is recorded unknown and charged, never zero."""
    provider = ProviderDouble(generation_error=httpx.ReadTimeout("synthetic timeout"))
    report = run_live_smoke(
        database_path,
        config=_config(max_retries=1),
        budget_usd=LIVE_BUDGET_CAP_USD,
        transport=httpx.MockTransport(provider.handler),
        clock=_clock,
    )

    assert report.outcome is SmokeOutcome.FAILED
    assert report.error_code is ErrorCode.PROVIDER_UNAVAILABLE
    assert report.result is not None
    assert report.result.status is OperationStatus.FAILED
    assert report.result.failures == (ErrorCode.PROVIDER_UNAVAILABLE,)
    assert report.result.spend.basis is SpendBasis.UNKNOWN
    assert report.result.spend.cost_micro_usd is None
    assert report.result.spend.input_tokens is None
    assert report.ledger.unknown_calls == 1
    assert report.ledger.unknown_charge_micro_usd == _smoke_ceiling().per_call_micro_usd
    # The possibly billed attempt was retried only after a fresh check: one check per attempt.
    assert len(provider.generation_requests()) == 2
    assert report.budget_checks == len(provider.requests)


def test_a_completion_that_reports_no_usage_is_recorded_unknown(database_path: Path) -> None:
    """A completion without a usage object yields an unknown row and a ceiling charge, not zero."""
    provider = ProviderDouble(generation=[_completion('{"value": "ok"}', None)])
    report = run_live_smoke(
        database_path,
        config=_config(),
        budget_usd=LIVE_BUDGET_CAP_USD,
        transport=httpx.MockTransport(provider.handler),
        clock=_clock,
    )

    assert report.outcome is SmokeOutcome.COMPLETE
    assert report.result is not None
    assert report.result.spend.basis is SpendBasis.UNKNOWN
    assert report.result.spend.cost_micro_usd is None
    assert report.ledger.unknown_calls == 1
    assert report.ledger.unknown_charge_micro_usd == _smoke_ceiling().per_call_micro_usd
    assert report.ledger.spent_micro_usd > report.ledger.recorded_cost_micro_usd


def test_a_provider_reported_cost_is_recorded_with_the_reported_basis(database_path: Path) -> None:
    """A usage object carrying a cost records that cost as `reported`, rounded up to micro-USD."""
    usage: Mapping[str, object] = {
        "prompt_tokens": 10,
        "completion_tokens": 2,
        "cost": "0.0001234",
    }
    provider = ProviderDouble(generation=[_completion('{"value": "ok"}', usage)])
    report = run_live_smoke(
        database_path,
        config=_config(),
        budget_usd=LIVE_BUDGET_CAP_USD,
        transport=httpx.MockTransport(provider.handler),
        clock=_clock,
    )

    assert report.result is not None
    assert report.result.spend.basis is SpendBasis.REPORTED
    assert report.result.spend.cost_micro_usd == 124
    assert report.result.spend.input_tokens == 10
    assert report.result.spend.output_tokens == 2


def test_a_completion_that_fails_validation_still_records_its_spend(database_path: Path) -> None:
    """Invalid model output fails the smoke, and the completion's usage is still a ledger row."""
    provider = ProviderDouble(generation=[_completion('{"wrong_field": "x"}', GENERATION_USAGE)])
    report = run_live_smoke(
        database_path,
        config=_config(),
        budget_usd=LIVE_BUDGET_CAP_USD,
        transport=httpx.MockTransport(provider.handler),
        clock=_clock,
    )

    assert report.outcome is SmokeOutcome.FAILED
    assert report.error_code is ErrorCode.INVALID_MODEL_OUTPUT
    assert report.result is not None
    assert report.result.status is OperationStatus.FAILED
    assert report.result.spend.cost_micro_usd == price_micro_usd(
        input_tokens=41, output_tokens=12, cached_input_tokens=9
    )


def test_an_authentication_failure_records_no_spend_row(database_path: Path) -> None:
    """A refused credential cannot have been billed, so the run writes no spend row for it."""
    provider = ProviderDouble(generation=[httpx.Response(401, json={"error": "synthetic"})])
    report = run_live_smoke(
        database_path,
        config=_config(max_retries=1),
        budget_usd=LIVE_BUDGET_CAP_USD,
        transport=httpx.MockTransport(provider.handler),
        clock=_clock,
    )

    assert report.outcome is SmokeOutcome.FAILED
    assert report.error_code is ErrorCode.PROVIDER_UNAVAILABLE
    assert report.result is None
    assert report.ledger.unknown_calls == 0
    assert report.ledger.records == 1
    assert len(provider.generation_requests()) == 1


def test_a_charge_recorded_after_the_reservation_still_stops_the_next_call(
    engine: Engine,
) -> None:
    """A retry decided on a fresh read refuses once another charge has consumed the balance."""
    _seed_ledger_run(engine)
    guard = _guard(engine)
    guard.reserve(RUN_A)
    # Another live path records spend between the reservation and the first attempt.
    _seed_ledger_run(engine, run_id=RUN_B)
    SqliteSpendLedger(engine).append(
        _scope(),
        _record(
            basis=SpendBasis.ESTIMATED,
            cost_micro_usd=LIVE_BUDGET_CAP_MICRO_USD - 500,
            input_tokens=1,
            output_tokens=1,
            run_id=RUN_B,
        ),
    )

    with pytest.raises(BudgetFailure) as caught:
        guard.before_call()

    assert caught.value.code is ErrorCode.BUDGET_EXCEEDED
    assert guard.checks == 0


# --------------------------------------------------------------------------------------------------
# Offline work never consults the ledger, and the CLI refuses live work in fixture mode.
# --------------------------------------------------------------------------------------------------


def test_offline_code_never_imports_the_ledger_or_its_policy() -> None:
    """No offline module imports the ledger adapter or the live budget policy."""
    backend = Path(__file__).resolve().parents[2]
    packages = [
        backend / "roleward" / "engine",
        backend / "roleward" / "api",
        backend / "roleward" / "adapters" / "llm",
    ]
    forbidden = {
        "roleward.adapters.persistence.spend",
        "roleward.engine.runtime.live_budget",
        "roleward.dev.live",
    }
    offenders: list[str] = []
    for package in packages:
        for path in package.rglob("*.py"):
            for target in _imported_modules(path):
                if target in forbidden and path.name != "live_budget.py":
                    offenders.append(f"{path.relative_to(backend)} -> {target}")
    assert offenders == []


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


def test_the_live_smoke_command_refuses_fixture_mode(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The developer command refuses to run without live settings and never contacts a provider."""
    database = tmp_path / "live.sqlite3"
    fixture_settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        llm_mode=LlmMode.FIXTURE,
        llm_base_url="",
        llm_api_key=SecretStr(""),
        llm_model="",
        db_path=database,
    )
    with caplog.at_level(logging.INFO, logger=dev_cli.DEV_LOGGER):
        with pytest.MonkeyPatch.context() as patcher:
            patcher.setattr(dev_cli, "load_settings", lambda: fixture_settings)
            status = dev_cli.main(["live-smoke", "--budget-usd", "30", "--db", str(database)])
    assert status == dev_cli.EXIT_LIVE_UNSUCCESSFUL
    assert any("fixture_mode" in record.getMessage() for record in caplog.records)


def test_the_smoke_proposal_is_the_synthetic_schema() -> None:
    """The smoke validates against its own one-field schema, not a product proposal."""
    assert LiveSmokeProposal.model_validate({"value": "ok"}).value == "ok"


def test_the_smoke_prompt_is_synthetic_and_carries_no_learner_text() -> None:
    """The smoke's prompt is code-owned, short and names no person, job or CV."""
    assert dev_live.SMOKE_PROMPT.startswith("# Live smoke")
    assert dev_live.SMOKE_TASK == "live-smoke"
    assert len(dev_live.SMOKE_CONTEXT.split()) < 20
