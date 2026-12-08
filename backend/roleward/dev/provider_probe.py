"""Measure Deploy completion limits with bounded synthetic requests and structure-only output."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Final, Literal, TypedDict, cast
from uuid import uuid7

from sqlalchemy.exc import SQLAlchemyError

from roleward.adapters.llm.capabilities import DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS
from roleward.adapters.llm.live import FINISH_REASONS, LiveGateway
from roleward.adapters.persistence.spend import SqliteSpendLedger, ensure_ledger_run
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.api.settings import LlmMode, Settings, SettingsError, load_settings
from roleward.dev.live import SMOKE_CONTEXT_TOKENS, SMOKE_OUTPUT_TOKENS, SMOKE_OWNER
from roleward.dev.optimize import EVALUATION_LIMITS, EVALUATION_OWNER
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.errors import RolewardError
from roleward.engine.runtime.live_budget import (
    LIVE_BUDGET_CAP_MICRO_USD,
    BudgetRefusedFailure,
    CallCeiling,
    LiveBudgetGuard,
    price_micro_usd,
    reported_cost_micro_usd,
    utc_now,
)
from roleward.engine.runtime.llm_pricing import DEPLOY_DEEPSEEK_ALIASES, DEPLOY_DEEPSEEK_MODEL

PROBE_CAP_MICRO_USD: Final[int] = 1_000_000

#: Model the diagnostic measures: the same versioned route live mode defaults to, so the probe
#: answers the question a deployment will actually ask. Deploy renames the unversioned alias to
#: this identity on every reply, so a reply is accepted under either route.
MODEL: Final[str] = DEPLOY_DEEPSEEK_MODEL
BASE_URL: Final[str] = "https://api-cdn.deploy.com/api/v1"
CEILINGS: Final[tuple[int, ...]] = (512, 2_048, 8_192, DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS)
USAGE_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "cached_tokens",
        "input_tokens",
        "output_tokens",
        "cached_input_tokens",
        "cache_read_input_tokens",
        "cache_creation_input_tokens",
        "created_cache_tokens",
        "multimodal_tokens",
        "reasoning_tokens",
        "thinking_tokens",
        "audio_tokens",
        "accepted_prediction_tokens",
        "rejected_prediction_tokens",
    }
)
USAGE_DETAILS: Final[frozenset[str]] = frozenset(
    {
        "prompt_tokens_details",
        "completion_tokens_details",
        "input_tokens_details",
        "output_tokens_details",
    }
)
REASONING_FIELDS: Final[tuple[str, ...]] = (
    "reasoning_content",
    "reasoning",
    "thinking",
    "thinking_content",
)
REQUEST_ID: Final[re.Pattern[str]] = re.compile(
    r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|chatcmpl-[A-Za-z0-9_-]{8,64}",
    re.IGNORECASE,
)
MODEL_ID: Final[re.Pattern[str]] = re.compile(r"[a-z0-9][a-z0-9._/-]{0,95}")

type Prompt = Literal["ordinary", "large"]
type Message = tuple[Literal["system", "user"], str]
type Outcome = Literal["answered", "empty-with-length", "refused", "transport error"]
type UsageSummary = dict[str, int | str | None | dict[str, int | None]]


@dataclass(frozen=True, slots=True)
class ProbeCase:
    """Describe one matrix cell without carrying its request messages."""

    prompt: Prompt
    max_tokens: int
    json_mode: bool = False


class ResponseSummary(TypedDict):
    """Report selected protocol metadata and lengths without generated text."""

    http_status: int | None
    finish_reason: str | None
    usage: UsageSummary
    content_length: int
    reasoning_fields: dict[str, int | None]
    model: str | None
    request_id: str | None
    outcome: Outcome


def build_matrix() -> tuple[ProbeCase, ...]:
    """Build the fixed sweep and a matched JSON-format try at the pinned limit.

    Returns:
        Cases ordered by ceiling, with the format trial last so a refusal cannot
        interrupt the ordinary comparison.
    """
    prompts: tuple[Prompt, ...] = ("ordinary", "large")
    return (
        *(ProbeCase(prompt, ceiling) for ceiling in CEILINGS for prompt in prompts),
        ProbeCase("large", CEILINGS[-1], json_mode=True),
    )


def _object(value: object) -> Mapping[str, object]:
    """Narrow an object from decoded JSON, whose object keys are strings."""
    return cast("Mapping[str, object]", value) if isinstance(value, dict) else {}


def _count(value: object) -> int | None:
    """Return a non-negative API count, or None for an absent or malformed figure."""
    return value if type(value) is int and value >= 0 else None


def _cost(value: object) -> Decimal | None:
    """Parse a bounded numeric cost without preserving an arbitrary provider string."""
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        return None
    try:
        amount = Decimal(value)
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and 0 <= amount <= 1_000_000 else None


def _usage(value: object) -> UsageSummary:
    """Copy allowlisted numeric usage fields and count unknown keys without copying them."""
    usage = _object(value)
    summary: UsageSummary = {key: _count(usage[key]) for key in USAGE_FIELDS & usage.keys()}
    for key in USAGE_DETAILS & usage.keys():
        details = _object(usage[key])
        summary[key] = {name: _count(details[name]) for name in USAGE_FIELDS & details.keys()}
        if extra := details.keys() - USAGE_FIELDS:
            summary[f"{key}_unrecognised_keys"] = len(extra)
    if "cost" in usage:
        amount = _cost(usage["cost"])
        summary["cost"] = str(amount) if amount is not None else None
    if extra := usage.keys() - USAGE_FIELDS - USAGE_DETAILS - {"cost"}:
        summary["unrecognised_keys"] = len(extra)
    return summary


def render_response(status: int | None, document: object) -> ResponseSummary:
    """Render allowlisted metadata and character lengths for one HTTP exchange.

    Args:
        status: HTTP status, or None if transport failed.
        document: Untrusted decoded JSON, or None if unavailable.

    Returns:
        A structure-only report with a closed outcome.
    """
    response = _object(document)
    choices_value = response.get("choices")
    choices = cast("list[object]", choices_value) if isinstance(choices_value, list) else []
    choice = _object(choices[0] if choices else None)
    message = _object(choice.get("message"))
    finish = choice.get("finish_reason")
    finish = finish if isinstance(finish, str) and finish in FINISH_REASONS else None
    content = message.get("content")
    content_length = len(content) if isinstance(content, str) else 0
    reasoning: dict[str, int | None] = {}
    # A null or malformed reasoning field still counts as present.
    for key in REASONING_FIELDS:
        if key in message:
            value = message[key]
            reasoning[key] = len(value) if isinstance(value, str) else None
    model = response.get("model")
    request_id = response.get("request_id", response.get("id"))
    if status is None:
        outcome: Outcome = "transport error"
    elif not 200 <= status < 300 or message.get("refusal") or finish == "content_filter":
        outcome = "refused"
    elif isinstance(content, str) and content.strip():
        outcome = "answered"
    elif finish == "length" and content_length == 0:
        outcome = "empty-with-length"
    else:
        outcome = "refused"
    return {
        "http_status": status,
        "finish_reason": finish,
        "usage": _usage(response.get("usage")),
        "content_length": content_length,
        "reasoning_fields": reasoning,
        "model": model if isinstance(model, str) and MODEL_ID.fullmatch(model) else None,
        "request_id": request_id
        if isinstance(request_id, str) and REQUEST_ID.fullmatch(request_id)
        else None,
        "outcome": outcome,
    }


def render_request(case: ProbeCase, messages: tuple[Message, ...]) -> dict[str, object]:
    """Return sent request fields and character counts without including message text."""
    return {
        "model": MODEL,
        "messages": [{"role": role, "characters": len(content)} for role, content in messages],
        "max_tokens": case.max_tokens,
        "response_format_requested": case.json_mode,
    }


def _messages(prompt: Prompt) -> tuple[Message, ...]:
    """Generate a small task or a constrained planning task from synthetic inputs."""
    system = "Solve the synthetic task and return a concise JSON object."
    if prompt == "ordinary":
        return (
            ("system", system),
            ("user", "Return the sum of 19 and 23 in a field called total."),
        )

    # Generated identifiers and constraints give the larger input no dependence on saved records.
    rows = "\n".join(
        f"R{index:02}: slot {index % 9 + 1} or {(index * 7) % 11 + 1}; "
        f"minutes {15 + (index * 13) % 56}; utility {1 + (index * 23) % 97}; "
        f"family {index % 6}; evidence E{index:02}; alternate R{(index + 17) % 48 + 1:02}."
        for index in range(1, 49)
    )
    instruction = (
        "Build a maximum-utility 12-activity schedule over 11 slots of 120 minutes each. "
        "Use exactly two activities per family, respect each activity's slot options, and do not "
        "select its alternate. Break ties by minimum total minutes, then lexicographically. "
        "Return selected activities, slots, copied evidence IDs, a utility total, and two rejected "
        "alternatives with short reasons. Use this synthetic inventory:\n"
    )
    return (("system", system), ("user", instruction + rows))


class _ProbeGateway(LiveGateway):
    """Use the adapter's single attempt without extra capability or repair calls."""

    def measure(self, case: ProbeCase) -> tuple[dict[str, object], ResponseSummary, bool]:
        """Send one synthetic request and return both structures and its possible billing flag."""
        messages = _messages(case.prompt)
        body: dict[str, object] = {
            "model": MODEL,
            "messages": [{"role": role, "content": content} for role, content in messages],
            "max_tokens": case.max_tokens,
        }
        if case.json_mode:
            body["response_format"] = {"type": "json_object"}
        # This adapter path exposes empty completions without triggering validation or a retry.
        exchange = self._attempt(body)
        response = exchange.response
        document: object = None
        if response is not None:
            try:
                document = response.json(parse_float=Decimal)
            except ValueError, InvalidOperation, RecursionError:
                pass
        status = None if response is None else response.status_code
        return (
            render_request(case, messages),
            render_response(status, document),
            exchange.may_be_billed,
        )


def _record(
    guard: LiveBudgetGuard, response: ResponseSummary, case: ProbeCase, *, may_be_billed: bool
) -> tuple[int, str | None, str | None]:
    """Record possible spend and return the ledger charge, basis and any stopping reason."""
    usage = response["usage"]
    input_tokens = _count(usage.get("prompt_tokens"))
    output_tokens = _count(usage.get("completion_tokens"))
    cached = _count(_object(usage.get("prompt_tokens_details")).get("cached_tokens"))
    reported = _cost(usage.get("cost"))
    if response["http_status"] in (401, 403):
        return 0, None, "authentication"
    if not may_be_billed and not usage:
        return 0, None, None

    record = guard.record_usage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_input_tokens=cached,
        reported_cost=reported,
    )
    charge = record.cost_micro_usd
    if input_tokens is None or output_tokens is None:
        # The ledger prices unknown usage at the conservative per-call envelope.
        return (
            guard.ceiling.per_call_micro_usd if charge is None else charge,
            record.basis.value,
            "usage_unverified",
        )
    expected = price_micro_usd(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_input_tokens=cached or 0,
        model=MODEL,
    )
    # Allow one micro-dollar for different rounding conventions at the same rates.
    reason = None
    if "cost" in usage and (
        reported is None or abs(reported_cost_micro_usd(reported) - expected) > 1
    ):
        reason = "unexpected_price"
    elif input_tokens > guard.ceiling.context_tokens or output_tokens > case.max_tokens:
        reason = "token_limit_exceeded"
    elif response["model"] not in (None, *DEPLOY_DEEPSEEK_ALIASES):
        reason = "model_mismatch"
    return expected if charge is None else charge, record.basis.value, reason


def _shared_spend(ledger: SqliteSpendLedger, guard: LiveBudgetGuard) -> int:
    """Read both developer spend scopes, counting the milestone's opening balance once."""
    smoke = ledger.totals(Scope(owner_id=SMOKE_OWNER, journey_id=None))
    smoke_ceiling = CallCeiling(
        context_tokens=SMOKE_CONTEXT_TOKENS, output_tokens=SMOKE_OUTPUT_TOKENS
    )
    return (
        guard.account().spent_micro_usd
        + smoke.recorded_cost_micro_usd
        + smoke.unknown_calls * smoke_ceiling.per_call_micro_usd
    )


def _run(ledger: SqliteSpendLedger, guard: LiveBudgetGuard, gateway: _ProbeGateway) -> int:
    """Check both caps before every request and emit only priced structures and totals."""
    opening = _shared_spend(ledger, guard)
    spent = 0
    stop_reason = None
    smallest: dict[tuple[Prompt, bool], int] = {}
    for case in build_matrix():
        # Unknown usage is charged at the full ledger envelope, even at a smaller request ceiling.
        if guard.ceiling.per_call_micro_usd > min(
            PROBE_CAP_MICRO_USD - spent,
            LIVE_BUDGET_CAP_MICRO_USD - _shared_spend(ledger, guard),
        ):
            stop_reason = "budget_exceeded"
            break
        request, response, may_be_billed = gateway.measure(case)
        charge, basis, stop_reason = _record(guard, response, case, may_be_billed=may_be_billed)
        spent += charge
        if response["outcome"] == "answered":
            smallest.setdefault((case.prompt, case.json_mode), case.max_tokens)
        print(
            json.dumps(
                {
                    "prompt": case.prompt,
                    "request": request,
                    "response": response,
                    "cost_micro_usd": charge,
                    "cost_basis": basis,
                },
                sort_keys=True,
            ),
            flush=True,
        )
        if stop_reason is None and response["outcome"] == "transport error":
            stop_reason = "transport_error"
        status = response["http_status"]
        # A refusal of the optional format is itself the last matrix result.
        if stop_reason is None and status is not None and not 200 <= status < 300:
            if not case.json_mode or status not in (400, 422):
                stop_reason = "http_refusal"
        if stop_reason is not None:
            break
    print(
        json.dumps(
            {
                "smallest_working_ceiling": {
                    "ordinary": smallest.get(("ordinary", False)),
                    "large": smallest.get(("large", False)),
                    "large_json": smallest.get(("large", True)),
                },
                "spent_micro_usd": spent,
                "probe_remaining_micro_usd": PROBE_CAP_MICRO_USD - spent,
                "shared_spent_before_micro_usd": opening,
                "shared_remaining_micro_usd": LIVE_BUDGET_CAP_MICRO_USD
                - _shared_spend(ledger, guard),
                "stop_reason": stop_reason,
            },
            sort_keys=True,
        ),
        flush=True,
    )
    return int(stop_reason is not None)


def _run_with_ledger(database: Path, settings: Settings) -> int:
    """Open the existing ledger, prepare a spend run and release both clients on exit."""
    scope = Scope(owner_id=EVALUATION_OWNER, journey_id=None)
    engine = create_sqlite_engine(database)
    try:
        ledger = SqliteSpendLedger(engine)
        guard = LiveBudgetGuard(
            ledger=ledger,
            scope=scope,
            model=MODEL,
            cap_micro_usd=LIVE_BUDGET_CAP_MICRO_USD,
            ceiling=CallCeiling.for_limits(EVALUATION_LIMITS),
        )
        run_id: RunId = f"run:{uuid7()}"
        guard.reserve(run_id)
        ensure_ledger_run(
            engine, scope=scope, run_id=run_id, operation="provider_probe", started_at=utc_now()
        )
        with closing(
            _ProbeGateway(
                base_url=BASE_URL,
                model=MODEL,
                api_key=settings.llm_api_key,
                timeout_seconds=settings.llm_timeout_seconds,
                max_retries=0,
            )
        ) as gateway:
            try:
                return _run(ledger, guard, gateway)
            finally:
                guard.finish()
    finally:
        engine.dispose()


def probe_provider(database: Path) -> int:
    """Run the live diagnostic using only the pinned environment and an explicit ledger file."""
    try:
        settings = load_settings(env_file=None)
        if not settings.llm_api_key.get_secret_value().strip():
            reason = "no_credential"
        elif (
            settings.llm_mode is not LlmMode.LIVE
            or settings.llm_model not in DEPLOY_DEEPSEEK_ALIASES
            or settings.llm_base_url.rstrip("/") != BASE_URL
        ):
            reason = "configuration_mismatch"
        elif not database.is_file():
            reason = "ledger_missing"
        else:
            return _run_with_ledger(database, settings)
    except BudgetRefusedFailure:
        reason = "budget_exceeded"
    except RolewardError, SettingsError, SQLAlchemyError, OSError, ValueError:
        # Error objects can carry database or provider details. Only report a closed reason.
        reason = "probe_failed"
    print(json.dumps({"stop_reason": reason}), flush=True)
    return 1
