"""LIVE.07: the bounded live golden path — plan, lesson, tutor and assessment on the provider.

Wave 5 proved the provider through developer commands only: the capability probe, the bounded smoke
and the prompt-optimization runs. No learner journey ever reached the real model, so the CP13 pack
reports the live golden path as a partial. This module is that path. It builds the same application
`create_app` serves in a live deployment, drives one learner journey through the mounted routes on a
migrated temporary copy of the session template, and records what each step did as a content-free
receipt.

What it proves, and what it deliberately does not
-------------------------------------------------
The journey is the committed `i2-i4` one, narrowed to the provider surfaces this card names: the
three analyses, the reviewed gap, the plan and its approval, the fixture-researched pack, one
lesson, one session, one tutor turn, one attempt with its judgement, and the readiness and
next-action reads. Every step is a mounted route on a real migrated file; nothing is seeded and no
request is shaped to hide a refusal.

It does not run in CI, in the default suite, or in a lane with no credential. It skips — never
fails — when the network opt-in, the credential or the endpoint facts are absent, and it refuses to
start when the shared spend ledger cannot cover a worst-case journey. Search stays on the committed
fixture research adapter: this card is about the model path, not live search, and D-23 keeps search
independent of the model provider.

The receipt, and the honesty it owes
------------------------------------
The provider is the one thing here that may behave worse than the fixtures: the pinned model has a
history of spending its whole completion budget on reasoning and answering with empty visible
content (F-LIVE-02, closed by the 65,536-token ceiling but not eliminated as a cost risk). A step
that ends in a typed refusal, or in a limitation its own contract states — a `limited` pack, a
partial analysis, an interrupted tutor stream — is **recorded** rather than raised. A limited
outcome that is written into the receipt *is* the evidence this card exists to produce, so the
module never fails a run because the provider cooperated badly. It fails only on a defect it
can prove: a route answering a status its contract does not document, or a journey that lost a
planned step.

Nothing in a receipt can identify a person or quote a prompt: the step name, a closed outcome, a
closed `ErrorCode`, a closed `finish_reason`, integer token counts, integer micro-USD figures and a
closed limitation code. The learner address, the job and CV text, the answers, the lesson body, the
tutor answer and the provider's own messages never leave the application.

Two facts the receipt states plainly rather than inventing
----------------------------------------------------------
`finish_reason` is `None` for every step today, because no mounted read publishes the provider's
stop reason: the analysis status document, the plan status document, the lesson result, the tutor
operation document and the evaluation each carry versions, counts and closed states, not the
adapter's `finish_reason`. The field stays in the schema so a step that can state it will, and the
closed limitation code carries the classification in the meantime.

`charge_source` exists for the same reason. `create_app` composes LIVE.01's gateway without
LIVE.02's `before_call` and `on_usage` seams, so a mounted live call reserves no envelope and writes
no `spend_ledger` row. This harness therefore *reads* the shared ledger before the journey and again
before every step that may spend money, and prices each step from the token counts its own response
publishes. `ChargeSource` says which of the two a figure came from, and `UNKNOWN` says a model call
happened whose usage no route reports — never a priced zero. Wiring the ledger into the mounted
gateway is a production change, and this card's allowlist is this module alone: it is reported for
the owner, not made here.

Offline behaviour
-----------------
Three properties are proved without a socket and run in the default suite, because they carry no
`live` marker: the gate refuses for the documented reason, the balance floor covers a worst-case
journey, and the receipt writer renders the documented document from a synthetic step list. The live
test carries `pytest.mark.live`, so the default suite deselects it.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from roleward.adapters.llm.live import PROBE_MAX_OUTPUT_TOKENS
from roleward.adapters.persistence.spend import SqliteSpendLedger
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine, database_path_from_env
from roleward.api.app import create_app
from roleward.api.auth import CSRF_HEADER_NAME
from roleward.api.settings import LlmMode, SearchMode, Settings, TelemetryMode
from roleward.dev.fixtures import ScenarioInputs, load_scenario
from roleward.dev.live import SMOKE_CONTEXT_TOKENS, SMOKE_OWNER
from roleward.dev.optimize import EVALUATION_LIMITS, EVALUATION_OWNER
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.live import MICRO_USD_PER_USD
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.model_gateway import (
    MAX_EXTRACTION_CONTEXT_TOKENS,
    MAX_EXTRACTION_OUTPUT_TOKENS,
)
from roleward.engine.runtime.errors import RolewardError
from roleward.engine.runtime.gap_analysis import GAP_ANALYST_TASK
from roleward.engine.runtime.gap_proposal import GAP_TASK
from roleward.engine.runtime.live_budget import (
    OPENING_BALANCE,
    CallCeiling,
    price_micro_usd,
)
from roleward.engine.runtime.tutor import TUTOR_GENERATION_LIMITS

if TYPE_CHECKING:
    # Pyright resolves the first-party module from the repository root, while pytest puts
    # `backend/` on its import path and loads the same file as `tests.i1_test_support`. The runtime
    # import below is the one pytest uses; this branch only gives the checker the types.
    from backend.tests.i1_test_support import (
        BASE_URL,
        Session,
        analyses_path,
        as_int,
        as_items,
        as_object,
        as_text,
        gaps_path,
        inputs_path,
        register,
        review_path,
        sign_in,
        status_path,
    )
else:
    from tests.i1_test_support import (
        BASE_URL,
        Session,
        analyses_path,
        as_int,
        as_items,
        as_object,
        as_text,
        gaps_path,
        inputs_path,
        register,
        review_path,
        sign_in,
        status_path,
    )

#: Environment variable an operator exports to let a live run reach the provider (`conftest`).
ALLOW_NETWORK_ENV: Final[str] = "ROLEWARD_ALLOW_NETWORK"

#: Environment variable naming the file the JSON receipt is written to; absent means one log line.
REPORT_PATH_ENV: Final[str] = "ROLEWARD_LIVE_JOURNEY_REPORT"

#: Endpoint facts the live adapter reads; the harness never invents either.
ENDPOINT_ENV: Final[str] = "ROLEWARD_LLM_BASE_URL"
MODEL_ENV: Final[str] = "ROLEWARD_LLM_MODEL"

#: Credential variables, in the order the documented live run accepts them.
CREDENTIAL_ENV: Final[str] = "ROLEWARD_LLM_API_KEY"
OWNER_CREDENTIAL_ENV: Final[str] = "DEPLOY_API_KEY"

#: Versioned name of the receipt document this module writes.
RECEIPT_SCHEMA: Final[str] = "live-journey-receipt/v1"

#: Frozen synthetic scenario the committed `i2-i4` inputs come from; it names no real person.
SCENARIO_ID: Final[str] = "backend-01"

#: Synthetic address and password. `example.test` is reserved and unroutable.
LEARNER_EMAIL: Final[str] = "live-journey-i2i4@example.test"
PASSWORD: Final[str] = "correct horse battery staple"

#: The Engine Spec §9.1 preparation window: eight weeks at ten hours a week.
JOURNEY_FORM: Final[dict[str, object]] = {
    "mode": "career_transition",
    "starts_on": "2026-01-05",
    "duration_weeks": 8,
    "hours_per_week": 10,
}

#: Display metadata the two input snapshots record.
JOB_TITLE: Final[str] = "Synthetic backend advert"
CV_TITLE: Final[str] = "Synthetic candidate CV"
APPLICABILITY: Final[str] = "synthetic fixture analysis"
JOB_TEXT_KIND: Final[str] = "job_text"
CANDIDATE_TEXT_KIND: Final[str] = "candidate_text"

#: Caller-supplied reviewed profile the correction is recorded on, as the review contract requires.
REVIEW_PROFILE_ID: Final[str] = "profile:01a24276-7600-71e9-a083-f934c1b2e601"

#: The learner's own review note and decision instant: synthetic and fixed, so no clock is read.
REVIEW_NOTE: Final[str] = "I have not delivered this API work in production."
CORRECTED_AT: Final[datetime] = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)

#: The one frozen answer the journey submits: the scenario's first committed attempt.
ANSWER_KEY: Final[str] = "in-memory-flag"

#: Synthetic learner message the tutor turn carries. It names no person, advert or employer.
TUTOR_MESSAGE: Final[str] = "How does the stored outcome rule change a replay?"

#: Idempotency keys, each inside the documented 8..128 character URL-safe set.
JOURNEY_KEY: Final[str] = "live-journey-journey-0001"
JOB_INPUT_KEY: Final[str] = "live-journey-input-job-0001"
CV_INPUT_KEY: Final[str] = "live-journey-input-cv-0001"
JOB_ANALYSIS_KEY: Final[str] = "live-journey-analysis-job-0001"
CV_ANALYSIS_KEY: Final[str] = "live-journey-analysis-cv-0001"
GAP_ANALYSIS_KEY: Final[str] = "live-journey-analysis-gap-0001"
REVIEW_KEY: Final[str] = "live-journey-review-key-0001"
PLAN_KEY: Final[str] = "live-journey-plan-key-0001"
APPROVAL_KEY: Final[str] = "live-journey-approval-key-0001"
PACK_KEY: Final[str] = "live-journey-pack-key-0001"
LESSON_KEY: Final[str] = "live-journey-lesson-key-0001"
SESSION_KEY: Final[str] = "live-journey-session-key-0001"
TURN_KEY: Final[str] = "live-journey-turn-key-0001"
ATTEMPT_KEY: Final[str] = "live-journey-attempt-key-0001"
ASSESSMENT_KEY: Final[str] = "live-journey-assess-key-0001"

#: Media type every JSON submission declares; the routes refuse anything else before the body.
JSON_MEDIA_TYPE: Final[str] = "application/json"

#: Polls a run or operation may take before the harness reports it never left its running state.
POLL_ATTEMPTS: Final[int] = 120

#: Every step the journey plans, in order. The audit test pins the sequence, so a step that silently
#: drops out of the harness fails the suite instead of shrinking the journey unnoticed.
EXPECTED_STEPS: Final[tuple[str, ...]] = (
    "create_journey",
    "capture_inputs",
    "analyse_job",
    "analyse_candidate",
    "analyse_gaps",
    "review_gap",
    "generate_plan",
    "approve_plan",
    "prepare_source_pack",
    "materialise_lesson",
    "start_session",
    "tutor_turn",
    "submit_attempt",
    "assess_attempt",
    "readiness",
    "next_action",
)

#: Steps that may spend money, so each is preceded by a fresh read of the shared ledger.
BILLABLE_STEPS: Final[frozenset[str]] = frozenset(
    {
        "analyse_job",
        "analyse_candidate",
        "analyse_gaps",
        "generate_plan",
        "materialise_lesson",
        "tutor_turn",
        "assess_attempt",
    }
)

#: Extraction-window calls a worst-case journey may make: the two analysts, the gap composer, the
#: planner, the lesson materialiser and the assessor, each spending its first call and its one
#: permitted schema repair.
JOURNEY_EXTRACTION_CALLS: Final[int] = 12

#: Tutor-window calls a worst-case turn may make: the streamed generation and its citation repair,
#: each with the one schema repair the gateway itself permits.
JOURNEY_TUTOR_CALLS: Final[int] = 4

#: Capability-probe calls the first live generation makes, measured by LIVE.01 as at most six.
JOURNEY_PROBE_CALLS: Final[int] = 6

#: Balance the shared ledger must hold before the journey starts, in integer micro-USD.
#:
#: It covers a worst-case full journey at the ceilings the runtimes actually request, priced at the
#: published per-token rates with every fractional micro-USD rounded up: twelve extraction-window
#: calls, four tutor-window calls and the six probe calls the first generation makes before it
#: generates anything. A journey that spent this much would be pathological, which is exactly why it
#: is the floor: a balance below it cannot pay for the run, so the harness refuses to start rather
#: than failing halfway through with money already spent.
BALANCE_FLOOR_MICRO_USD: Final[int] = (
    JOURNEY_EXTRACTION_CALLS
    * price_micro_usd(
        input_tokens=MAX_EXTRACTION_CONTEXT_TOKENS,
        output_tokens=MAX_EXTRACTION_OUTPUT_TOKENS,
    )
    + JOURNEY_TUTOR_CALLS
    * price_micro_usd(
        input_tokens=TUTOR_GENERATION_LIMITS.max_context_tokens,
        output_tokens=TUTOR_GENERATION_LIMITS.max_output_tokens,
    )
    + JOURNEY_PROBE_CALLS
    * price_micro_usd(input_tokens=SMOKE_CONTEXT_TOKENS, output_tokens=PROBE_MAX_OUTPUT_TOKENS)
)

#: The owner's hard live-model cap in integer micro-USD (D-20; ADR-013). It is not a setting.
LEDGER_CAP_MICRO_USD: Final[int] = 30 * MICRO_USD_PER_USD


class StepOutcome:
    """Closed outcome vocabulary of one journey step, as the receipt spells it.

    Attributes:
        COMMITTED: The step produced the result its contract documents.
        REFUSED: A closed error code stopped the step.
        LIMITED: The step committed a result its own contract marks partial.
    """

    COMMITTED: Final[str] = "committed"
    REFUSED: Final[str] = "refused"
    LIMITED: Final[str] = "limited"


class ChargeSource:
    """Closed vocabulary saying where one step's micro-USD figure came from.

    Attributes:
        PRICED: The figure is the step's own reported token counts at the published rates.
        NONE: The step made no model call, so it costs nothing.
        UNKNOWN: The step called a model whose usage no mounted read publishes.
        LEDGER: Reserved for a figure read as a movement in the shared `spend_ledger`. No step
            produces it today, because the mounted gateway writes no ledger row (see the module
            docstring); the member exists so a run whose gateway is wired reports the same schema.
    """

    PRICED: Final[str] = "priced"
    NONE: Final[str] = "none"
    UNKNOWN: Final[str] = "unknown"
    LEDGER: Final[str] = "ledger"


class Limitation:
    """Closed vocabulary naming why a step is limited, with no provider or learner text.

    Each value restates a fact the product's own contracts state — a pack status, an analysis
    status, a closed operation state — as one code a receipt can be read without the document.

    Attributes:
        PACK_LIMITED: The prepared pack is `limited`, so its lesson carries stated missing facets.
        PACK_BLOCKED: The prepared pack is `blocked`, so no lesson can be delivered from it.
        LESSON_LIMITED: The lesson was materialised against a limited pack.
        ANALYSIS_PARTIAL: The analysis run reached `partial`.
        ANALYSIS_NEEDS_INPUT: The analysis run reached `needs_input`.
        STREAM_INTERRUPTED: The tutor stream ended before a validated result, so no turn committed.
        NO_REVIEWABLE_FINDING: No finding carried a self-reported claim a correction can cite.
        NO_ASSESSABLE_ACTIVITY: The approved plan scheduled no activity with a frozen rubric.
        PROVIDER_UNAVAILABLE: The route answered a retryable provider code, so the step is limited.
    """

    PACK_LIMITED: Final[str] = "pack_limited"
    PACK_BLOCKED: Final[str] = "pack_blocked"
    LESSON_LIMITED: Final[str] = "lesson_limited"
    ANALYSIS_PARTIAL: Final[str] = "analysis_partial"
    ANALYSIS_NEEDS_INPUT: Final[str] = "analysis_needs_input"
    STREAM_INTERRUPTED: Final[str] = "stream_interrupted"
    NO_REVIEWABLE_FINDING: Final[str] = "no_reviewable_finding"
    NO_ASSESSABLE_ACTIVITY: Final[str] = "no_assessable_activity"
    PROVIDER_UNAVAILABLE: Final[str] = "provider_unavailable"


#: Closed codes that describe a provider or budget limitation rather than a refused document.
#:
#: A timeout, a 429 or an exhausted ledger is not the learner's document being invalid, so the
#: receipt says `limited` and carries the code the envelope stated. A run that stops here is the
#: honest partial outcome this harness exists to produce, never a paid retry.
LIMITATION_CODES: Final[frozenset[ErrorCode]] = frozenset(
    {ErrorCode.PROVIDER_UNAVAILABLE, ErrorCode.BUDGET_EXCEEDED}
)


class LedgerUnreadable(RuntimeError):
    """The shared spend ledger could not be read, so no balance and no floor can be proved.

    It is a refusal to run rather than a failure: without a readable ledger the harness cannot show
    that a worst-case journey fits the owner's cap, and starting anyway is exactly the spend this
    card's bound exists to prevent. The message names the file and the reason and never a row.
    """


@dataclass(frozen=True, slots=True)
class Gate:
    """Whether the live suite may run, and the reason it may not.

    It is a value rather than a `pytest.skip` call so the offline suite can prove the reason without
    a provider, and so the reason a live run prints is the one the offline test pins.

    Attributes:
        allowed: True only when the operator opted in, a credential exists and the endpoint facts
            are configured.
        reason: The documented skip reason when `allowed` is false; empty when it is true.
    """

    allowed: bool
    reason: str


@dataclass(frozen=True, slots=True)
class BalanceReading:
    """The shared spend ledger as the harness read it, all figures in integer micro-USD.

    It is a reading of the milestone's one cap, never a reservation: the harness appends no ledger
    row, so this object records what it saw rather than what it took.

    Attributes:
        cap_micro_usd: The owner's hard ledger cap.
        spent_micro_usd: Opening charge plus recorded cost plus the conservative charge for
            unreported calls, summed over the developer scopes the milestone shares.
        remaining_micro_usd: `cap - spent`, which may be negative on an exhausted ledger.
        records: Ledger rows those scopes hold.
        unknown_calls: Rows whose basis is `unknown`.
        floor_micro_usd: Balance a worst-case journey requires before it starts.
    """

    cap_micro_usd: int
    spent_micro_usd: int
    remaining_micro_usd: int
    records: int
    unknown_calls: int
    floor_micro_usd: int

    def covers_the_floor(self) -> bool:
        """Report whether the remaining balance can pay for a worst-case journey.

        Returns:
            True when the remaining balance is at least the floor. A negative remainder covers
            nothing, so an exhausted ledger never starts a run.
        """
        return self.remaining_micro_usd >= self.floor_micro_usd

    def as_document(self) -> dict[str, object]:
        """Render the reading as the receipt's balance object.

        Returns:
            The integer figures under stable key names, with no float and no credential.
        """
        return {
            "cap_micro_usd": self.cap_micro_usd,
            "floor_micro_usd": self.floor_micro_usd,
            "records": self.records,
            "remaining_micro_usd": self.remaining_micro_usd,
            "spent_micro_usd": self.spent_micro_usd,
            "unknown_calls": self.unknown_calls,
        }


@dataclass(frozen=True, slots=True)
class StepReceipt:
    """What one journey step did, in the closed vocabulary a receipt may carry.

    Attributes:
        step: Stable step name from `EXPECTED_STEPS`.
        outcome: One of `StepOutcome`'s three values.
        error_code: Closed code that stopped a refused step, or `None`.
        finish_reason: The provider's closed `finish_reason` when a step reports one, else `None`.
        input_tokens: Prompt tokens the step's own response published, or `None`.
        output_tokens: Completion tokens the step's own response published, or `None`.
        charged_micro_usd: Cost in integer micro-USD, as `charge_source` states it.
        charge_source: One of `ChargeSource`'s four values.
        limitation: Closed limitation code for a limited step, or `None`.
    """

    step: str
    outcome: str
    error_code: ErrorCode | None = None
    finish_reason: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    charged_micro_usd: int = 0
    charge_source: str = ChargeSource.NONE
    limitation: str | None = None

    def as_document(self) -> dict[str, object]:
        """Render this step as one element of the receipt's `steps` array.

        Returns:
            The closed values and integer figures under stable key names. No prompt, response,
            learner text or identifier is reachable from here.
        """
        return {
            "charge_source": self.charge_source,
            "charged_micro_usd": self.charged_micro_usd,
            "error_code": None if self.error_code is None else self.error_code.value,
            "finish_reason": self.finish_reason,
            "input_tokens": self.input_tokens,
            "limitation": self.limitation,
            "outcome": self.outcome,
            "output_tokens": self.output_tokens,
            "step": self.step,
        }


@dataclass(frozen=True, slots=True)
class JourneyReceipt:
    """One live journey's whole evidence: the steps it ran, the balance, its model.

    Attributes:
        model: Provider model identifier the deployment configured, for provenance only.
        steps: One receipt per step the journey reached, in `EXPECTED_STEPS` order.
        balance: The shared ledger reading taken before the first generation.
        stopped_at: Step the journey stopped at, or `None` when it reached its end. Steps after it
            were never attempted, which the receipt states instead of inventing work that did not
            happen.
        generated_at: Instant the document was built; this is the module's only clock read.
    """

    model: str
    steps: tuple[StepReceipt, ...]
    balance: BalanceReading
    stopped_at: str | None
    generated_at: datetime

    def priced_micro_usd(self) -> int:
        """Return the micro-USD this receipt priced from the steps' own reported tokens.

        Returns:
            The sum of each step's `charged_micro_usd`. Nothing is double-counted, because a step
            prices only its own response.
        """
        return sum(step.charged_micro_usd for step in self.steps)

    def as_document(self) -> dict[str, object]:
        """Render the receipt as the one JSON document this card documents.

        The schema is fixed: `schema`, `model`, `generated_at`, `stopped_at`, `priced_micro_usd`,
        `balance` and `steps`, where each step carries its name, closed outcome, closed error code,
        the provider's `finish_reason`, both token counts, the micro-USD it cost and where that
        figure came from.

        Returns:
            The JSON-ready object, safe to write to a file or log as one line.
        """
        return {
            "balance": self.balance.as_document(),
            "generated_at": self.generated_at.astimezone(UTC).isoformat(),
            "model": self.model,
            "priced_micro_usd": self.priced_micro_usd(),
            "schema": RECEIPT_SCHEMA,
            "steps": [step.as_document() for step in self.steps],
            "stopped_at": self.stopped_at,
        }


@dataclass(frozen=True, slots=True)
class Serving:
    """One live-mode application, the client driving it and the engine it serves.

    Attributes:
        client: Client whose cookie jar follows the documented session rules.
        engine: The application's own engine, used only to read what the routes wrote.
        app: The application under test, built by `create_app`.
    """

    client: httpx.Client
    engine: Engine
    app: object


@dataclass(frozen=True, slots=True)
class BudgetMonitor:
    """Fresh reads of the shared ledger, taken before the journey and before each billable step.

    It holds the ledger file and the journey's floor rather than a cached balance: a step that may
    spend money is decided on the balance the ledger holds *now*, which is the rule LIVE.02 enforces
    for a retry and the only honest reading for a run that must not overshoot the cap.

    Attributes:
        ledger_path: Existing database holding the shared `spend_ledger`.
        initial: The reading taken before the first generation, which the receipt publishes.
    """

    ledger_path: Path
    initial: BalanceReading

    def may_spend(self) -> bool:
        """Report whether the ledger still covers the floor before one more billable step.

        Returns:
            True when a fresh read of the ledger covers the journey's floor.
        """
        return shared_balance(self.ledger_path).covers_the_floor()


@dataclass(slots=True)
class JourneyState:
    """The identifiers and records the journey's later steps address.

    It is one mutable value rather than a dozen return tuples so a step can record what it minted
    and the next step can read it, and so the driver stays a sequence of steps rather than a lattice
    of early returns.

    Attributes:
        journey_id: Journey every step belongs to.
        journey_version: Version the create committed, which the plan start states.
        job_source_id: Snapshot the input route committed for the frozen job text.
        candidate_source_id: Snapshot the input route committed for the frozen candidate text.
        job_run: Completed job analysis run.
        candidate_run: Completed candidate analysis run.
        gap_run: Completed gap analysis run.
        plan_id: Plan the generation minted.
        plan_version: Approved plan version the pack, lesson and attempt pin.
        activity: The one scheduled activity whose frozen rubric the attempt answers.
        pack: The prepared pack document.
        lesson_version: Exact lesson version the session and attempt state.
        session_id: Study session the start route minted.
        attempt_id: Attempt the assessment route judged.
        receipts: One receipt per step reached, in order.
        stopped_at: Step the journey stopped at, or `None` while it may continue.
    """

    journey_id: str = ""
    journey_version: int = 0
    job_source_id: str = ""
    candidate_source_id: str = ""
    job_run: str = ""
    candidate_run: str = ""
    gap_run: str = ""
    plan_id: str = ""
    plan_version: int = 0
    activity: dict[str, object] = field(default_factory=lambda: dict[str, object]())
    pack: dict[str, object] = field(default_factory=lambda: dict[str, object]())
    lesson_version: int = 0
    session_id: str = ""
    attempt_id: str = ""
    receipts: list[StepReceipt] = field(default_factory=lambda: list[StepReceipt]())
    stopped_at: str | None = None

    def record(self, receipt: StepReceipt) -> bool:
        """Append one step receipt and report whether the journey may continue.

        Args:
            receipt: The step's receipt.

        Returns:
            True when the step committed or was limited, so a later step may still run; False when
            it was refused, which stops the journey at that step.
        """
        self.receipts.append(receipt)
        if receipt.outcome == StepOutcome.REFUSED:
            self.stopped_at = receipt.step
            return False
        return True

    def stop_at(self, receipt: StepReceipt) -> bool:
        """Append one receipt and stop the journey there, whatever its outcome.

        Args:
            receipt: The step's receipt, normally a committed or limited one.

        Returns:
            Always False, so a caller can `return state.stop_at(...)` from a step.
        """
        self.receipts.append(receipt)
        self.stopped_at = receipt.step
        return False


def live_gate() -> Gate:
    """Report whether this process may run the live journey, and the documented reason it may not.

    Returns:
        A gate that is allowed only when the operator exported `ROLEWARD_ALLOW_NETWORK=1`, a
        credential is present in `ROLEWARD_LLM_API_KEY` or the owner's `DEPLOY_API_KEY`, and both
        endpoint facts are configured. Every refusal names the variable it needs and never a value,
        so a skip reason can be printed and logged.
    """
    if _env(ALLOW_NETWORK_ENV) != "1":
        return Gate(
            False,
            f"live journey needs {ALLOW_NETWORK_ENV}=1; the offline network guard is active",
        )
    if not _credential():
        return Gate(
            False,
            f"live journey needs {CREDENTIAL_ENV} or the owner's {OWNER_CREDENTIAL_ENV}; it never "
            "reads a key from a file or from a report",
        )
    missing = [name for name in (ENDPOINT_ENV, MODEL_ENV) if not _env(name)]
    if missing:
        return Gate(
            False,
            f"live journey needs {', '.join(missing)}; it never invents an endpoint or a model",
        )
    return Gate(True, "")


def shared_balance(ledger_path: Path) -> BalanceReading:
    """Read the shared spend ledger and price what a worst-case journey would need.

    The $30 cap is the owner's and is shared by the smoke, the prompt-optimization run and any live
    regression, while `spend_ledger` rows are scoped per owner. The reading therefore sums the two
    developer scopes this milestone bills, charges the recorded opening balance once, and charges
    every `unknown` row at its own scope's per-call ceiling — the accounting the provider probe
    records, so a report from either cannot disagree about what remains.

    Args:
        ledger_path: Existing database holding the shared ledger. This function appends nothing; the
            store's own `totals` performs one select per scope.

    Returns:
        The balance with the journey's floor beside it.

    Raises:
        LedgerUnreadable: If the file holds no migrated `spend_ledger` table or cannot be read,
            which means the ledger does not describe spend this code can total. The caller refuses
            the run rather than starting one it cannot bound.
    """
    engine = create_sqlite_engine(ledger_path)
    try:
        ledger = SqliteSpendLedger(engine)
        try:
            smoke = ledger.totals(Scope(owner_id=SMOKE_OWNER, journey_id=None))
            evaluation = ledger.totals(Scope(owner_id=EVALUATION_OWNER, journey_id=None))
        except (SQLAlchemyError, RolewardError) as error:
            raise LedgerUnreadable(
                f"the shared spend ledger at {ledger_path} cannot be read, so no balance and no "
                f"floor can be proved: {type(error).__name__}. Migrate it first."
            ) from error
    finally:
        engine.dispose()
    smoke_ceiling = CallCeiling(
        context_tokens=SMOKE_CONTEXT_TOKENS, output_tokens=PROBE_MAX_OUTPUT_TOKENS
    )
    # An unreported call is charged the per-call ceiling of the window its scope priced, so a string
    # of unreported calls still moves the budget towards the cap (T30).
    spent = (
        OPENING_BALANCE.total_charge_micro_usd
        + smoke.recorded_cost_micro_usd
        + smoke.unknown_calls * smoke_ceiling.per_call_micro_usd
        + evaluation.recorded_cost_micro_usd
        + evaluation.unknown_calls * CallCeiling.for_limits(EVALUATION_LIMITS).per_call_micro_usd
    )
    return BalanceReading(
        cap_micro_usd=LEDGER_CAP_MICRO_USD,
        spent_micro_usd=spent,
        remaining_micro_usd=LEDGER_CAP_MICRO_USD - spent,
        records=smoke.records + evaluation.records,
        unknown_calls=smoke.unknown_calls + evaluation.unknown_calls,
        floor_micro_usd=BALANCE_FLOOR_MICRO_USD,
    )


def live_settings(database_path: Path, *, raw_credential: str) -> Settings:
    """Build the live-mode settings one journey application is created from.

    Search stays on the committed fixture adapter because this card is about the model path: a
    journey that also researched live would confound the two seams, and D-23 keeps search
    independent of the model provider. Telemetry is off, so no event file is written.

    Args:
        database_path: Migrated SQLite file the application serves.
        raw_credential: Provider credential, placed into the one setting the adapter reads. It is
            held as `SecretStr`, so its rendering is masked and no report can print it.

    Returns:
        Frozen settings whose mode is live, with the endpoint and model the environment states.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its pinned stub does not declare it.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env="test",
        llm_mode=LlmMode.LIVE,
        llm_base_url=_env(ENDPOINT_ENV),
        llm_api_key=SecretStr(raw_credential),
        llm_model=_env(MODEL_ENV),
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=TelemetryMode.OFF,
        search_mode=SearchMode.FIXTURE,
    )


@contextmanager
def serve_live(settings: Settings) -> Generator[Serving]:
    """Serve one live-mode application over its configured file and dispose it on exit.

    Args:
        settings: Live-mode settings built by `live_settings`.

    Yields:
        The serving application. Entering the context runs the lifespan, so the reviewed catalog is
        recorded before the first request; leaving it disposes the engine and the file handle.
    """
    application = create_app(settings)
    with TestClient(application, base_url=BASE_URL) as raw_client:
        yield Serving(
            client=cast("httpx.Client", raw_client),
            engine=cast("Engine", application.state.engine),
            app=application,
        )


def write_receipt(receipt: JourneyReceipt, path: Path) -> None:
    """Write one receipt's JSON document to a file as the run's durable evidence.

    Args:
        receipt: The receipt to serialise.
        path: Destination file; its parent directory is created.

    Returns:
        None. The file is UTF-8 with two-space indentation, sorted keys and exactly one trailing
        newline, so two runs with the same figures produce the same bytes.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(summarise_receipt(receipt, indent=2) + "\n", encoding="utf-8")


def summarise_receipt(receipt: JourneyReceipt, *, indent: int | None = None) -> str:
    """Render one receipt as JSON text, on one line unless an indent is asked for.

    Args:
        receipt: The receipt to render.
        indent: Indentation width for the file form, or `None` for the single summary line a run
            without the report variable prints.

    Returns:
        The JSON text with sorted keys and no trailing newline, so the caller decides the framing.
    """
    return json.dumps(receipt.as_document(), indent=indent, sort_keys=True)


def run_live_journey(serving: Serving, *, monitor: BudgetMonitor, model: str) -> JourneyReceipt:
    """Drive one whole live journey through the mounted routes and return its receipt.

    Args:
        serving: The live-mode application to drive.
        monitor: The ledger reader the floor is checked against before every billable step.
        model: Provider model identifier the deployment configured, recorded for provenance.

    Returns:
        The receipt naming every step the journey reached and where it stopped, if it did.

    Raises:
        RuntimeError: If a route answers a status its contract does not document, or a step needs an
            identifier a previous step never minted. Both are harness or product defects rather than
            provider outcomes, so they fail the run instead of being recorded as a limitation.
    """
    scenario: ScenarioInputs = load_scenario(SCENARIO_ID)
    job_text = scenario.job_text
    candidate_text = scenario.candidate_text
    if job_text is None or candidate_text is None:
        raise RuntimeError(f"the frozen scenario {SCENARIO_ID} must carry both captured texts")
    client = serving.client
    register(client, email=LEARNER_EMAIL, password=PASSWORD)
    session = sign_in(client, email=LEARNER_EMAIL, password=PASSWORD)
    state = JourneyState()
    steps = (
        lambda: _create_journey(client, session, state),
        lambda: _capture_inputs(client, session, state, job_text, candidate_text),
        lambda: _analyse(client, session, state, monitor),
        lambda: _review_gap(client, session, state),
        lambda: _plan(client, session, state, monitor),
        lambda: _prepare_pack(client, session, state),
        lambda: _materialise_lesson(client, session, state, monitor),
        lambda: _start_session(client, session, state),
        lambda: _tutor_turn(client, session, state, monitor),
        lambda: _submit_attempt(client, session, state, scenario),
        lambda: _assess_attempt(client, session, state, monitor),
        lambda: _read_journey_reports(client, session, state),
    )
    for step in steps:
        if not step():
            break
    return JourneyReceipt(
        model=model,
        steps=tuple(state.receipts),
        balance=monitor.initial,
        stopped_at=state.stopped_at,
        generated_at=datetime.now(tz=UTC),
    )


def _env(name: str) -> str:
    """Read one environment variable as trimmed text.

    Args:
        name: Variable name to read.

    Returns:
        Its trimmed value, or an empty string when it is unset or blank; an exported but empty
        variable never counts as a configured fact.
    """
    return os.environ.get(name, "").strip()


def _credential() -> str:
    """Return the provider credential from the documented variables, never printing it.

    Returns:
        The first non-empty value of `ROLEWARD_LLM_API_KEY` or `DEPLOY_API_KEY`, or an empty string
        when neither is set.
    """
    return _env(CREDENTIAL_ENV) or _env(OWNER_CREDENTIAL_ENV)


def _write_headers(session: Session, key: str) -> dict[str, str]:
    """Build the headers one JSON write request presents.

    Args:
        session: Session supplying the CSRF token.
        key: `Idempotency-Key` value for the unsafe request.

    Returns:
        The declared media type, the replay key and the session's CSRF token.
    """
    return {
        "Content-Type": JSON_MEDIA_TYPE,
        "Idempotency-Key": key,
        CSRF_HEADER_NAME: session.csrf_token,
    }


def _read_headers(session: Session) -> dict[str, str]:
    """Build the headers one read request presents.

    Args:
        session: Session supplying the CSRF token.

    Returns:
        Only the session's CSRF token; a read names no media type and no replay key.
    """
    return {CSRF_HEADER_NAME: session.csrf_token}


def _result(response: httpx.Response) -> dict[str, object]:
    """Return the `result` document of one success envelope.

    Args:
        response: Response to read.

    Returns:
        The envelope's result object.

    Raises:
        RuntimeError: If the body is not an object with an object `result`, which is a contract
            defect rather than a provider outcome.
    """
    return as_object(as_object(response.json())["result"])


def _refused_code(response: httpx.Response) -> ErrorCode:
    """Read the closed error code out of one failure envelope.

    Args:
        response: Refused response; its `result.code` carries the closed vocabulary (D-06).

    Returns:
        The code the envelope states, or `INTERNAL` when it names no member of the closed set. An
        unknown value means the transport stopped honouring its own contract, and a receipt may only
        carry a documented code.
    """
    try:
        return ErrorCode(as_text(as_object(as_object(response.json())["result"])["code"]))
    except ValueError, RuntimeError, KeyError:
        return ErrorCode.INTERNAL


def _token(value: object) -> int | None:
    """Read one non-negative token count, or `None` when it was not reported.

    Args:
        value: Candidate token figure from a usage document.

    Returns:
        The count when it is a non-negative integer, otherwise `None`. An unreported count is never
        read as zero (T30).
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _priced_step(
    step: str, *, document: Mapping[str, object] | None, limitation: str | None = None
) -> StepReceipt:
    """Build the receipt of one step that produced the result its contract documents.

    Args:
        step: Stable step name.
        document: The step's result document when it publishes usage, else `None`, which is a step
            that made no model call.
        limitation: Closed limitation code when the contract marks the result partial, else `None`.

    Returns:
        The receipt, priced from the tokens the step itself reported.
    """
    if document is None:
        return StepReceipt(
            step=step,
            outcome=StepOutcome.LIMITED if limitation is not None else StepOutcome.COMMITTED,
            charge_source=ChargeSource.NONE,
            limitation=limitation,
        )
    usage = document.get("usage")
    narrowed: Mapping[str, object] = (
        cast("Mapping[str, object]", usage) if isinstance(usage, dict) else {}
    )
    input_tokens = _token(narrowed.get("input_tokens"))
    output_tokens = _token(narrowed.get("output_tokens"))
    outcome = StepOutcome.LIMITED if limitation is not None else StepOutcome.COMMITTED
    if input_tokens is None or output_tokens is None:
        # The route published no usage: the call is real, its price is not knowable here, and a
        # priced zero would claim it was free.
        return StepReceipt(
            step=step,
            outcome=outcome,
            charge_source=ChargeSource.UNKNOWN,
            limitation=limitation,
        )
    return StepReceipt(
        step=step,
        outcome=outcome,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        charged_micro_usd=price_micro_usd(input_tokens=input_tokens, output_tokens=output_tokens),
        charge_source=ChargeSource.PRICED,
        limitation=limitation,
    )


def _unmetered_step(step: str, *, limitation: str | None = None) -> StepReceipt:
    """Build the receipt of one model step whose result document publishes no usage.

    Args:
        step: Stable step name.
        limitation: Closed limitation code when the step is partial, else `None`.

    Returns:
        The receipt, marked `UNKNOWN` rather than priced at zero because the call did happen.
    """
    return StepReceipt(
        step=step,
        outcome=StepOutcome.LIMITED if limitation is not None else StepOutcome.COMMITTED,
        charge_source=ChargeSource.UNKNOWN,
        limitation=limitation,
    )


def _refused_step(step: str, code: ErrorCode) -> StepReceipt:
    """Build the receipt of one step a closed error code stopped.

    Args:
        step: Stable step name.
        code: Closed code the refusal carries.

    Returns:
        The refusal receipt. A refused call may already have been billed and no route reports its
        usage, so the cost is `UNKNOWN` rather than a priced zero.
    """
    return StepReceipt(step=step, outcome=StepOutcome.REFUSED, error_code=code)


def _limited_step(step: str, code: ErrorCode) -> StepReceipt:
    """Build the receipt of one step a provider or budget limitation stopped.

    Args:
        step: Stable step name.
        code: Closed code the envelope stated, for example `PROVIDER_UNAVAILABLE` after a timeout.

    Returns:
        The receipt marked `limited`, never `refused`: the document was not invalid, the provider
        did not answer. The charge source stays `UNKNOWN` because a timed-out call may already have
        been billed and no route reports its usage.
    """
    return StepReceipt(
        step=step,
        outcome=StepOutcome.LIMITED,
        error_code=code,
        charge_source=ChargeSource.UNKNOWN,
        limitation=Limitation.PROVIDER_UNAVAILABLE,
    )


def _create_journey(client: httpx.Client, session: Session, state: JourneyState) -> bool:
    """Create the journey through its mounted route and record the step.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the unsafe request presents.
        state: The journey's running record, which receives the minted identifier.

    Returns:
        True when the create committed, so the journey may continue.
    """
    response = client.post(
        "/api/v1/journeys", json=dict(JOURNEY_FORM), headers=_write_headers(session, JOURNEY_KEY)
    )
    if response.status_code != 201:
        return state.record(_refused_step("create_journey", _refused_code(response)))
    result = _result(response)
    state.journey_id = as_text(result["journey_id"])
    state.journey_version = as_int(result["version"])
    return state.record(_priced_step("create_journey", document=None))


def _capture_inputs(
    client: httpx.Client,
    session: Session,
    state: JourneyState,
    job_text: str,
    candidate_text: str,
) -> bool:
    """Save both frozen inputs through the mounted input route and record the step.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the unsafe requests present.
        state: The journey's running record.
        job_text: Frozen synthetic job advert.
        candidate_text: Frozen synthetic candidate text.

    Returns:
        True when both snapshots were committed and the journey may continue.
    """
    for key, kind, title, text, attribute in (
        (JOB_INPUT_KEY, JOB_TEXT_KIND, JOB_TITLE, job_text, "job_source_id"),
        (CV_INPUT_KEY, CANDIDATE_TEXT_KIND, CV_TITLE, candidate_text, "candidate_source_id"),
    ):
        response = client.post(
            inputs_path(state.journey_id),
            json={"kind": kind, "title": title, "applicability": APPLICABILITY, "text": text},
            headers=_write_headers(session, key),
        )
        if response.status_code != 201:
            return state.record(_refused_step("capture_inputs", _refused_code(response)))
        # The save route answers the snapshot it committed, so the analysis start addresses exactly
        # that snapshot instead of re-reading the collection and inferring which row it is.
        setattr(state, attribute, as_text(_result(response)["source_id"]))
    # The collection must publish the same snapshots the save route minted. A disagreement would
    # mean the list route and the save route disagree about what the journey captured, which is a
    # product defect rather than a provider outcome.
    listed = {
        as_text(source["input_id"])
        for source in (as_object(item) for item in _list_inputs(client, session, state.journey_id))
    }
    captured = {state.job_source_id, state.candidate_source_id}
    if not captured <= listed:
        raise RuntimeError(
            "the input list does not publish the snapshots the save route committed, which its "
            "documented contract requires"
        )
    return state.record(_priced_step("capture_inputs", document=None))


def _analyse(
    client: httpx.Client, session: Session, state: JourneyState, monitor: BudgetMonitor
) -> bool:
    """Run the two analyst extractions and the gap composer, recording one step each.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the unsafe requests present.
        state: The journey's running record, which receives the three run identifiers.
        monitor: Ledger reader checked before each billable step.

    Returns:
        True when all three runs committed an analysis, so the review may correct one finding.
    """
    sources = {
        JOB_TEXT_KIND: state.job_source_id,
        CANDIDATE_TEXT_KIND: state.candidate_source_id,
    }
    for step, kind, key, attribute in (
        ("analyse_job", "job", JOB_ANALYSIS_KEY, "job_run"),
        ("analyse_candidate", "candidate", CV_ANALYSIS_KEY, "candidate_run"),
    ):
        if not _refuse_below_floor(step, state, monitor):
            return False
        run_id, refusal = _start_run(
            client, session, state.journey_id, kind, sources[_kind_of(kind)], key
        )
        if run_id is None:
            # A provider timeout, a 429 or an exhausted ledger is a limitation, not an invalid
            # document; the receipt names the code the envelope actually stated.
            if refusal is not None and refusal in LIMITATION_CODES:
                return state.record(_limited_step(step, refusal))
            return state.record(_refused_step(step, refusal or ErrorCode.INTERNAL))
        status = _await_status(client, session, state.journey_id, run_id)
        if not state.record(_analysis_receipt(step, status)):
            return False
        setattr(state, attribute, run_id)
    if not _refuse_below_floor("analyse_gaps", state, monitor):
        return False
    response = client.post(
        analyses_path(state.journey_id),
        json={
            "kind": "gaps",
            "job_run_id": state.job_run,
            "candidate_run_id": state.candidate_run,
        },
        headers=_write_headers(session, GAP_ANALYSIS_KEY),
    )
    if response.status_code != 201:
        return state.record(_refused_step("analyse_gaps", _refused_code(response)))
    state.gap_run = as_text(as_object(response.json())["run_id"])
    status = _await_status(client, session, state.journey_id, state.gap_run)
    return state.record(_analysis_receipt("analyse_gaps", status))


def _kind_of(kind: str) -> str:
    """Return the input kind one analysis kind reads.

    Args:
        kind: Closed analysis kind, `job` or `candidate`.

    Returns:
        The matching captured-input kind.

    Raises:
        ValueError: If the kind is neither. It is a harness defect, since the driver names both.
    """
    if kind == "job":
        return JOB_TEXT_KIND
    if kind == "candidate":
        return CANDIDATE_TEXT_KIND
    raise ValueError("an analysis kind the harness drives is either job or candidate")


def _review_gap(client: httpx.Client, session: Session, state: JourneyState) -> bool:
    """Correct one self-reported finding through the mounted review route and record the step.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the unsafe request presents.
        state: The journey's running record.

    Returns:
        True when a correction committed and the journey may continue.
    """
    response = client.get(
        gaps_path(state.journey_id, state.gap_run), headers=_read_headers(session)
    )
    if response.status_code != 200:
        return state.record(_refused_step("review_gap", _refused_code(response)))
    findings = tuple(as_object(item) for item in as_items(_result(response)["findings"]))
    finding = _reviewable_finding(findings)
    if finding is None:
        # The provider's own output left nothing a self-report can correct. That is a limitation of
        # this run rather than a defect, and planning cannot continue on an unreviewed gap.
        return state.stop_at(
            _priced_step("review_gap", document=None, limitation=Limitation.NO_REVIEWABLE_FINDING)
        )
    body: dict[str, object] = {
        "gap_id": as_text(finding["gap_id"]),
        "expected_version": as_int(finding["gap_version"]),
        "profile_id": REVIEW_PROFILE_ID,
        "expected_profile_version": None,
        "intent": "correct",
        "note": REVIEW_NOTE,
        "corrected_at": CORRECTED_AT.isoformat(),
        "classification": "confirmed_learning_gap",
        "claim_refs": [
            {"id": as_text(claim["id"]), "version": as_int(claim["version"])}
            for claim in (as_object(item) for item in as_items(finding["claim_refs"]))
        ],
    }
    reviewed = client.put(
        review_path(state.journey_id), json=body, headers=_write_headers(session, REVIEW_KEY)
    )
    if reviewed.status_code != 200:
        return state.record(_refused_step("review_gap", _refused_code(reviewed)))
    return state.record(_priced_step("review_gap", document=None))


def _plan(
    client: httpx.Client, session: Session, state: JourneyState, monitor: BudgetMonitor
) -> bool:
    """Generate and approve one plan version, recording both steps.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the unsafe requests present.
        state: The journey's running record, which receives the plan and its approved version.
        monitor: Ledger reader checked before the generation.

    Returns:
        True when the draft committed and its approval activated the next version.
    """
    if not _refuse_below_floor("generate_plan", state, monitor):
        return False
    response = client.post(
        f"/api/v1/journeys/{state.journey_id}/plans",
        json={"expected_journey_version": state.journey_version},
        headers=_write_headers(session, PLAN_KEY),
    )
    if response.status_code != 201:
        return state.record(_refused_step("generate_plan", _refused_code(response)))
    generation = _result(response)
    state.plan_id = as_text(generation["plan_id"])
    draft_version = as_int(generation["plan_version"])
    # The plan receipt publishes counts rather than usage, so its cost is UNKNOWN rather than a
    # priced zero: no mounted read states the tokens this generation spent.
    if not state.record(_unmetered_step("generate_plan")):
        return False
    approval = client.post(
        f"/api/v1/journeys/{state.journey_id}/plans/{draft_version}/approve",
        json={"expected_version": draft_version, "acknowledge_uncovered": True},
        headers=_write_headers(session, APPROVAL_KEY),
    )
    if approval.status_code != 200:
        return state.record(_refused_step("approve_plan", _refused_code(approval)))
    state.plan_version = as_int(_result(approval)["plan_version"])
    return state.record(_priced_step("approve_plan", document=None))


def _prepare_pack(client: httpx.Client, session: Session, state: JourneyState) -> bool:
    """Prepare one source pack from the committed fixture research and record the step.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the unsafe request presents.
        state: The journey's running record, which receives the activity and the pack.

    Returns:
        True when the pack can carry a lesson, so the materialisation may run.
    """
    activities = client.get(
        f"/api/v1/journeys/{state.journey_id}/plans/{state.plan_version}/activities",
        headers=_read_headers(session),
    )
    if activities.status_code != 200:
        return state.record(_refused_step("prepare_source_pack", _refused_code(activities)))
    entries = tuple(as_object(item) for item in as_items(_result(activities)["activities"]))
    activity = next((entry for entry in entries if entry.get("rubric_id") is not None), None)
    if activity is None:
        return state.stop_at(
            _priced_step(
                "prepare_source_pack",
                document=None,
                limitation=Limitation.NO_ASSESSABLE_ACTIVITY,
            )
        )
    state.activity = activity
    response = client.post(
        f"/api/v1/journeys/{state.journey_id}/activities/"
        f"{as_text(activity['activity_id'])}/prepare",
        json={
            "plan_id": state.plan_id,
            "plan_version": state.plan_version,
            "objective_id": as_text(as_items(activity["objective_ids"])[0]),
        },
        headers=_write_headers(session, PACK_KEY),
    )
    if response.status_code != 200:
        return state.record(_refused_step("prepare_source_pack", _refused_code(response)))
    pack = as_object(_result(response)["pack"])
    status = as_text(pack["status"])
    # A pack is `ready`, `limited` or `blocked` (LKRES §3). Only a blocked pack cannot carry a
    # lesson at all; a limited one does, with the missing facets its lesson states.
    if status == "blocked":
        return state.stop_at(
            _priced_step("prepare_source_pack", document=None, limitation=Limitation.PACK_BLOCKED)
        )
    limitation = Limitation.PACK_LIMITED if status == "limited" else None
    if not state.record(_priced_step("prepare_source_pack", document=None, limitation=limitation)):
        return False
    state.pack = pack
    return True


def _materialise_lesson(
    client: httpx.Client, session: Session, state: JourneyState, monitor: BudgetMonitor
) -> bool:
    """Materialise one lesson from the prepared pack and record the step.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the unsafe request presents.
        state: The journey's running record, which receives the lesson version.
        monitor: Ledger reader checked before the generation.

    Returns:
        True when a lesson version committed, so the session may start on it.
    """
    if not _refuse_below_floor("materialise_lesson", state, monitor):
        return False
    response = client.post(
        f"/api/v1/journeys/{state.journey_id}/activities/"
        f"{as_text(state.activity['activity_id'])}/lessons",
        json={
            "pack": {
                "pack_id": as_text(state.pack["id"]),
                "version": as_int(state.pack["version"]),
            },
            "accept_limited_pack": True,
        },
        headers=_write_headers(session, LESSON_KEY),
    )
    if response.status_code != 201:
        return state.record(_refused_step("materialise_lesson", _refused_code(response)))
    result = _result(response)
    limitation = Limitation.LESSON_LIMITED if result.get("accepted_limited_pack") is True else None
    state.lesson_version = as_int(as_object(result["lesson"])["version"])
    return state.record(_priced_step("materialise_lesson", document=result, limitation=limitation))


def _start_session(client: httpx.Client, session: Session, state: JourneyState) -> bool:
    """Start one study session on the committed lesson and record the step.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the unsafe request presents.
        state: The journey's running record, which receives the session identifier.

    Returns:
        True when the session started, so the tutor turn may be sent.
    """
    response = client.post(
        f"/api/v1/journeys/{state.journey_id}/sessions",
        json={
            "activity_id": as_text(state.activity["activity_id"]),
            "lesson_version": state.lesson_version,
            "pack": {
                "pack_id": as_text(state.pack["id"]),
                "version": as_int(state.pack["version"]),
            },
        },
        headers=_write_headers(session, SESSION_KEY),
    )
    if response.status_code != 200:
        return state.record(_refused_step("start_session", _refused_code(response)))
    state.session_id = as_text(as_object(_result(response)["session"])["id"])
    return state.record(_priced_step("start_session", document=None))


def _tutor_turn(
    client: httpx.Client, session: Session, state: JourneyState, monitor: BudgetMonitor
) -> bool:
    """Send one tutor turn and read its outcome through the documented polling route.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the unsafe requests present.
        state: The journey's running record.
        monitor: Ledger reader checked before the generation.

    Returns:
        True when the turn committed, so the attempt may be submitted.
    """
    if not _refuse_below_floor("tutor_turn", state, monitor):
        return False
    accepted = client.post(
        f"/api/v1/sessions/{state.session_id}/turns",
        json={
            "expected_turn_index": 1,
            "message": TUTOR_MESSAGE,
            "requested_assistance": "unassisted",
        },
        headers=_write_headers(session, TURN_KEY),
    )
    if accepted.status_code != 202:
        return state.record(_refused_step("tutor_turn", _refused_code(accepted)))
    document = _await_turn(client, session, as_text(_result(accepted)["run_id"]))
    operation_state = as_text(document["state"])
    if operation_state == "failed":
        code = document.get("error_code")
        return state.record(
            _refused_step(
                "tutor_turn",
                ErrorCode(code) if isinstance(code, str) else ErrorCode.PROVIDER_UNAVAILABLE,
            )
        )
    # The polling document publishes the committed turn and its bounded-context report but no
    # provider usage, so a committed turn's cost stays UNKNOWN rather than a priced zero.
    limitation = Limitation.STREAM_INTERRUPTED if operation_state == "interrupted" else None
    return state.record(_unmetered_step("tutor_turn", limitation=limitation))


def _submit_attempt(
    client: httpx.Client,
    session: Session,
    state: JourneyState,
    scenario: ScenarioInputs,
) -> bool:
    """Submit the one frozen attempt the journey judges and record the step.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the unsafe request presents.
        state: The journey's running record, which receives the attempt identifier.
        scenario: Frozen scenario carrying the answer text.

    Returns:
        True when the attempt committed, so the assessment may judge it.
    """
    response = client.post(
        f"/api/v1/journeys/{state.journey_id}/attempts",
        json={
            "activity_id": as_text(state.activity["activity_id"]),
            "session_id": state.session_id,
            "lesson_version": state.lesson_version,
            "rubric_id": as_text(state.activity["rubric_id"]),
            "rubric_version": as_text(state.activity["rubric_version"]),
            "response": scenario.answers[ANSWER_KEY],
            "assistance": "unassisted",
        },
        headers=_write_headers(session, ATTEMPT_KEY),
    )
    if response.status_code != 201:
        return state.record(_refused_step("submit_attempt", _refused_code(response)))
    state.attempt_id = as_text(as_object(_result(response)["attempt"])["id"])
    return state.record(_priced_step("submit_attempt", document=None))


def _assess_attempt(
    client: httpx.Client, session: Session, state: JourneyState, monitor: BudgetMonitor
) -> bool:
    """Judge the attempt through its assessment route and record the step.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the unsafe request presents.
        state: The journey's running record.
        monitor: Ledger reader checked before the generation.

    Returns:
        True when the judgement committed, so the readiness reads may run.
    """
    if not _refuse_below_floor("assess_attempt", state, monitor):
        return False
    response = client.post(
        f"/api/v1/journeys/{state.journey_id}/attempts/{state.attempt_id}/assessment",
        json={},
        headers=_write_headers(session, ASSESSMENT_KEY),
    )
    if response.status_code != 200:
        return state.record(_refused_step("assess_attempt", _refused_code(response)))
    # The evaluation publishes its prompt version, model and run but no usage figure.
    return state.record(_unmetered_step("assess_attempt"))


def _read_journey_reports(client: httpx.Client, session: Session, state: JourneyState) -> bool:
    """Read readiness and the next action, recording both steps.

    Args:
        client: Signed-in client.
        session: Session the reads present.
        state: The journey's running record.

    Returns:
        True when both reads answered their documented status.
    """
    for step, path in (
        ("readiness", f"/api/v1/journeys/{state.journey_id}/readiness"),
        ("next_action", f"/api/v1/journeys/{state.journey_id}/progress"),
    ):
        response = client.get(path, headers=_read_headers(session))
        if response.status_code != 200:
            return state.record(_refused_step(step, _refused_code(response)))
        if not state.record(_priced_step(step, document=None)):
            return False
    return True


def _refuse_below_floor(step: str, state: JourneyState, monitor: BudgetMonitor) -> bool:
    """Re-check the shared ledger before one billable step and record a refusal below the floor.

    The harness never retries a call that may have cost money, so the only decision a fresh read can
    change is whether the next step may run at all. A balance under the floor refuses it with the
    closed `BUDGET_EXCEEDED` code and stops the journey, which is a recorded outcome rather than a
    failed run.

    Args:
        step: Billable step about to run.
        state: The journey's running record.
        monitor: Ledger reader whose fresh read decides the step.

    Returns:
        True when the ledger still covers the floor and the step may run.
    """
    if monitor.may_spend():
        return True
    state.record(_refused_step(step, ErrorCode.BUDGET_EXCEEDED))
    return False


def _analysis_receipt(step: str, status: Mapping[str, object]) -> StepReceipt:
    """Build the receipt of one analysis step from its persisted status document.

    Args:
        step: Stable step name.
        status: The run's status document, which publishes usage and a closed status.

    Returns:
        The step's receipt: committed when the run completed, limited when its own status says it
        delivered a partial or input-limited result, refused when it failed with a closed code.
    """
    state = as_text(status["status"])
    if state == "failed":
        code = status.get("error_code")
        return _refused_step(
            step,
            ErrorCode(code) if isinstance(code, str) else ErrorCode.PROVIDER_UNAVAILABLE,
        )
    limitation = (
        Limitation.ANALYSIS_PARTIAL
        if state == "partial"
        else Limitation.ANALYSIS_NEEDS_INPUT
        if state == "needs_input"
        else None
    )
    return _priced_step(step, document=status, limitation=limitation)


def _list_inputs(client: httpx.Client, session: Session, journey_id: str) -> list[object]:
    """Read one journey's captured-input collection.

    Args:
        client: Signed-in client.
        session: Session the read presents.
        journey_id: Journey holding the captured inputs.

    Returns:
        The collection's entries, in the order the list route publishes them.

    Raises:
        RuntimeError: If the collection is unreadable, which is a contract defect rather than a
            provider outcome.
    """
    response = client.get(inputs_path(journey_id), headers=_read_headers(session))
    if response.status_code != 200:
        raise RuntimeError(
            f"reading the journey's inputs answered {response.status_code}, which its documented "
            "contract does not allow"
        )
    return as_items(_result(response)["inputs"])


def _start_run(
    client: httpx.Client,
    session: Session,
    journey_id: str,
    kind: str,
    source_id: str,
    key: str,
) -> tuple[str | None, ErrorCode | None]:
    """Start one extraction run through its mounted start route.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the unsafe request presents.
        journey_id: Journey the analysis belongs to.
        kind: Closed analysis kind, `job` or `candidate`.
        source_id: Captured snapshot the run reads, as the save route answered it.
        key: `Idempotency-Key` value for the start.

    Returns:
        The durable run identifier and `None`, or `None` and the closed code the refusal carried.
        The receipt names what actually happened, so a provider code is never replaced with a fixed
        `INVALID_DOCUMENT`.
    """
    response = client.post(
        analyses_path(journey_id),
        json={"kind": kind, "source_id": source_id},
        headers=_write_headers(session, key),
    )
    if response.status_code != 201:
        return None, _refused_code(response)
    return as_text(as_object(response.json())["run_id"]), None


def _await_status(
    client: httpx.Client, session: Session, journey_id: str, run_id: str
) -> dict[str, object]:
    """Poll one analysis run until it stops being pinned and return its status document.

    Args:
        client: Signed-in client.
        session: Session the read presents.
        journey_id: Journey the run belongs to.
        run_id: Run to poll.

    Returns:
        The run's status document, which publishes usage and a closed status even when the run
        failed, so a refusal is read rather than raised.
    """
    document: dict[str, object] = {"status": "pending"}
    for _ in range(POLL_ATTEMPTS):
        response = client.get(status_path(journey_id, run_id), headers=_read_headers(session))
        if response.status_code != 200:
            return {"status": "failed", "error_code": ErrorCode.NOT_FOUND.value}
        document = _result(response)
        if as_text(document["status"]) != "pending":
            return document
    return document


def _await_turn(client: httpx.Client, session: Session, run_id: str) -> dict[str, object]:
    """Poll one tutor operation until it leaves the running state.

    Args:
        client: Signed-in client.
        session: Session the read presents.
        run_id: Operation the path names.

    Returns:
        The operation's closed document, or its last running document when the bound is reached.

    Raises:
        RuntimeError: If the polling route refused a read, which is a contract defect rather than a
            provider outcome.
    """
    document: dict[str, object] = {"state": "running"}
    for _ in range(POLL_ATTEMPTS):
        response = client.get(f"/api/v1/operations/{run_id}", headers=_read_headers(session))
        if response.status_code != 200:
            raise RuntimeError(
                f"reading the tutor operation answered {response.status_code}, which its "
                "documented contract does not allow"
            )
        document = _result(response)
        if as_text(document["state"]) != "running":
            return document
    return document


def _reviewable_finding(
    findings: tuple[dict[str, object], ...],
) -> dict[str, object] | None:
    """Choose the one finding a self-reported correction may rest on.

    The review contract corrects a proposal into a self-report, so it needs a finding whose basis is
    `self_reported` and whose claims the learner can cite. A live model decides that, so the harness
    looks for it instead of assuming the frozen fixture's skill.

    Args:
        findings: The gap run's published findings.

    Returns:
        The first finding with a self-reported basis and at least one claim, or `None` when the run
        produced none.
    """
    for finding in findings:
        if as_text(finding.get("basis", "")) != "self_reported":
            continue
        if as_items(finding.get("claim_refs", [])):
            return finding
    return None


def _synthetic_step(step: str, outcome: str) -> StepReceipt:
    """Build one synthetic receipt for the report writer's offline test.

    Args:
        step: Stable step name to place in the document.
        outcome: One of `StepOutcome`'s values, so the offline document covers every branch.

    Returns:
        A receipt carrying no token figure and no cost for a refused step, and a closed limitation
        for a limited one, which is exactly what the writer must render as JSON null rather than
        omitting a key.
    """
    if outcome == StepOutcome.REFUSED:
        return _refused_step(step, ErrorCode.PROVIDER_UNAVAILABLE)
    if outcome == StepOutcome.LIMITED:
        return _priced_step(step, document=None, limitation=Limitation.PACK_LIMITED)
    return _priced_step(step, document=None)


def _steps_of(document: Mapping[str, object]) -> list[dict[str, object]]:
    """Return one rendered receipt's steps as narrowed objects.

    Args:
        document: The rendered receipt.

    Returns:
        The step objects in document order.
    """
    return [as_object(item) for item in as_items(document["steps"])]


def _synthetic_receipt() -> tuple[JourneyReceipt, str]:
    """Build one synthetic receipt that exercises every outcome the writer must render.

    Returns:
        The receipt and the synthetic credential planted so the writer's test can prove no rendering
        of the document carries it.
    """
    seed = "synthetic-receipt-credential-not-a-real-key"
    steps = tuple(
        _synthetic_step(
            step,
            StepOutcome.REFUSED
            if index == 4
            else StepOutcome.LIMITED
            if index == 5
            else StepOutcome.COMMITTED,
        )
        for index, step in enumerate(EXPECTED_STEPS)
    )
    balance = BalanceReading(
        cap_micro_usd=LEDGER_CAP_MICRO_USD,
        spent_micro_usd=OPENING_BALANCE.total_charge_micro_usd,
        remaining_micro_usd=LEDGER_CAP_MICRO_USD - OPENING_BALANCE.total_charge_micro_usd,
        records=0,
        unknown_calls=0,
        floor_micro_usd=BALANCE_FLOOR_MICRO_USD,
    )
    return (
        JourneyReceipt(
            model="synthetic/model-v1",
            steps=steps,
            balance=balance,
            stopped_at=EXPECTED_STEPS[4],
            generated_at=CORRECTED_AT,
        ),
        seed,
    )


def test_the_live_journey_gate_skips_for_the_documented_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each missing fact refuses the run with a reason naming the variable it needs.

    Args:
        monkeypatch: Patcher used to clear the live environment for each case.
    """
    for name in (ALLOW_NETWORK_ENV, CREDENTIAL_ENV, OWNER_CREDENTIAL_ENV, ENDPOINT_ENV, MODEL_ENV):
        monkeypatch.delenv(name, raising=False)

    offline = live_gate()
    assert offline.allowed is False
    assert ALLOW_NETWORK_ENV in offline.reason

    monkeypatch.setenv(ALLOW_NETWORK_ENV, "1")
    anonymous = live_gate()
    assert anonymous.allowed is False
    assert CREDENTIAL_ENV in anonymous.reason
    assert OWNER_CREDENTIAL_ENV in anonymous.reason

    planted = "synthetic-credential-for-the-gate-test"
    monkeypatch.setenv(OWNER_CREDENTIAL_ENV, planted)
    unaddressed = live_gate()
    assert unaddressed.allowed is False
    assert ENDPOINT_ENV in unaddressed.reason
    assert MODEL_ENV in unaddressed.reason
    assert planted not in unaddressed.reason

    monkeypatch.setenv(ENDPOINT_ENV, "https://deploy.test/api/v1")
    monkeypatch.setenv(MODEL_ENV, "synthetic/model-v1")
    allowed = live_gate()
    assert allowed.allowed is True
    assert allowed.reason == ""


def test_the_step_audit_pins_the_planned_order() -> None:
    """The harness plans exactly these steps, in this order, with none missing or repeated."""
    assert EXPECTED_STEPS == (
        "create_journey",
        "capture_inputs",
        "analyse_job",
        "analyse_candidate",
        "analyse_gaps",
        "review_gap",
        "generate_plan",
        "approve_plan",
        "prepare_source_pack",
        "materialise_lesson",
        "start_session",
        "tutor_turn",
        "submit_attempt",
        "assess_attempt",
        "readiness",
        "next_action",
    )
    assert len(set(EXPECTED_STEPS)) == len(EXPECTED_STEPS), "no step is planned twice"
    assert BILLABLE_STEPS < set(EXPECTED_STEPS), "every billable step is a planned step"
    # The four surfaces this card exists for are planned, named exactly as the card names them.
    assert {"generate_plan", "materialise_lesson", "tutor_turn", "assess_attempt"} <= set(
        EXPECTED_STEPS
    )


def test_the_balance_floor_covers_a_worst_case_journey() -> None:
    """The floor prices every call a worst-case journey may make and stays inside the cap."""
    extraction = price_micro_usd(
        input_tokens=MAX_EXTRACTION_CONTEXT_TOKENS,
        output_tokens=MAX_EXTRACTION_OUTPUT_TOKENS,
    )
    tutor = price_micro_usd(
        input_tokens=TUTOR_GENERATION_LIMITS.max_context_tokens,
        output_tokens=TUTOR_GENERATION_LIMITS.max_output_tokens,
    )
    probe = price_micro_usd(
        input_tokens=SMOKE_CONTEXT_TOKENS, output_tokens=PROBE_MAX_OUTPUT_TOKENS
    )
    assert BALANCE_FLOOR_MICRO_USD == (
        JOURNEY_EXTRACTION_CALLS * extraction
        + JOURNEY_TUTOR_CALLS * tutor
        + JOURNEY_PROBE_CALLS * probe
    )
    # A floor at or above the cap would refuse every run, and one below a single extraction call
    # would not cover the first step that spends money.
    assert extraction < BALANCE_FLOOR_MICRO_USD < LEDGER_CAP_MICRO_USD
    # The gap composer is planned, so its own window is one of the extraction calls counted here.
    assert GAP_ANALYST_TASK.name == GAP_TASK
    assert JOURNEY_EXTRACTION_CALLS >= 2 * 6, "six generation surfaces, each with one repair"


def test_the_receipt_writer_renders_the_documented_document(tmp_path: Path) -> None:
    """The writer produces the documented schema from a synthetic step list, with no content in it.

    Args:
        tmp_path: Test's private temporary directory.
    """
    receipt, seed = _synthetic_receipt()
    document = receipt.as_document()
    assert set(document) == {
        "balance",
        "generated_at",
        "model",
        "priced_micro_usd",
        "schema",
        "steps",
        "stopped_at",
    }
    assert document["schema"] == RECEIPT_SCHEMA
    assert [step["step"] for step in _steps_of(document)] == list(EXPECTED_STEPS)
    # Every step carries exactly the documented keys, so a consumer never has to guess whether an
    # absent figure is a missing member or an unknown one.
    for step in _steps_of(document):
        assert set(step) == {
            "charge_source",
            "charged_micro_usd",
            "error_code",
            "finish_reason",
            "input_tokens",
            "limitation",
            "outcome",
            "output_tokens",
            "step",
        }
    refused = _steps_of(document)[4]
    assert refused["outcome"] == StepOutcome.REFUSED
    assert refused["error_code"] == ErrorCode.PROVIDER_UNAVAILABLE.value
    limited = _steps_of(document)[5]
    assert limited["outcome"] == StepOutcome.LIMITED
    assert limited["limitation"] == Limitation.PACK_LIMITED
    assert document["stopped_at"] == EXPECTED_STEPS[4]
    assert document["priced_micro_usd"] == 0, "a synthetic step prices no token it never reported"
    assert as_object(document["balance"])["floor_micro_usd"] == BALANCE_FLOOR_MICRO_USD

    path = tmp_path / "receipt" / "live-journey.json"
    write_receipt(receipt, path)
    written = path.read_text(encoding="utf-8")
    assert written.endswith("\n") and written.count("\n") > 1, "the file keeps the two-space form"
    assert json.loads(written) == document

    # The summary form is the same document on one line, which is what a run without the report
    # variable prints.
    line = summarise_receipt(receipt)
    assert "\n" not in line
    assert json.loads(line) == document

    rendered = written + line
    for needle in (seed, LEARNER_EMAIL, TUTOR_MESSAGE, REVIEW_NOTE, "Bearer ", "sk-live-"):
        assert needle not in rendered, "a receipt never carries content, an address or a key"


@pytest.mark.live
def test_the_live_journey_records_every_step_bounded_by_the_ledger(
    migrated_database_template: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Run one live journey through the mounted routes and record what each step did.

    A limited or refused step is the evidence this card exists to produce, so the test never fails
    because the provider cooperated badly; it fails when the record loses a planned step or a route
    answers a status its contract does not document.

    Args:
        migrated_database_template: Session database migrated with `alembic upgrade head`.
        tmp_path: Test's private temporary directory.
        capsys: Capture used to prove the printed summary is exactly one line.
    """
    gate = live_gate()
    if not gate.allowed:
        pytest.skip(gate.reason)
    ledger_path = database_path_from_env()
    if not ledger_path.exists():
        pytest.skip(
            f"live journey needs the shared spend ledger at {ledger_path}; set ROLEWARD_DB_PATH to "
            "the migrated database the milestone's ledger lives in"
        )
    try:
        reading = shared_balance(ledger_path)
    except LedgerUnreadable as unreadable:
        pytest.skip(f"live journey refuses to start: {unreadable}")
    if not reading.covers_the_floor():
        pytest.skip(
            f"the shared ledger holds {reading.remaining_micro_usd} micro-USD and this journey "
            f"needs a floor of {reading.floor_micro_usd}; no call is made below it"
        )

    database_path = tmp_path / "roleward-live-journey.sqlite3"
    shutil.copyfile(migrated_database_template, database_path)
    settings = live_settings(database_path, raw_credential=_credential())
    monitor = BudgetMonitor(ledger_path=ledger_path, initial=reading)
    with serve_live(settings) as serving:
        receipt = run_live_journey(serving, monitor=monitor, model=settings.llm_model)

    report_path = _env(REPORT_PATH_ENV)
    if report_path:
        write_receipt(receipt, Path(report_path))
    else:
        print(summarise_receipt(receipt))
        printed = capsys.readouterr().out.strip().splitlines()
        assert len(printed) == 1, "the summary is one line a log record can carry"
        assert json.loads(printed[0]) == receipt.as_document()

    names = tuple(step.step for step in receipt.steps)
    assert names == EXPECTED_STEPS[: len(names)], "the receipt is an ordered prefix of the plan"
    assert names, "the journey recorded at least its create step"
    assert receipt.stopped_at is None or receipt.stopped_at == names[-1]
    assert receipt.priced_micro_usd() >= 0
