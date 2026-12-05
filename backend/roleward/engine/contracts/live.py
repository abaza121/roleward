"""Live spend, budget, prompt-variant and live-smoke contracts (plan §7.1, §7.2, §7.4).

Plan §7.2 stores one `spend_ledger` row per live call with "input/output/cached tokens, integer
`cost_micro_usd`, `reported`/`estimated`/`unknown`, recorded_at" and makes it "the hard-cap source".
Plan §7.4 adds the bounded live evaluation: a labelled case set, a variant manifest, a cost report
and one promotion decision, all sharing the owner's single $30 ledger.

Three rules shape this module.

**Money is integer micro-USD, never a float.** A ledger that mixes a `float` dollar amount with an
integer balance cannot prove that a cap held, so `MicroUsd` is a strict non-negative integer,
`micro_usd_for_tokens` prices a token count with exact integer arithmetic, and `BudgetState` keeps
`remaining == cap - spent` as a model invariant. A published per-million-token price is an integer
in micro-USD, and rounding a fractional micro-USD always rounds *up*, so an estimate can never
under-report what a call may cost.

**Unknown is not zero.** LKRES §9 and T30 require unknown usage to be recorded as unknown, and
Engine Spec §4.4 says a provider timeout "may have incurred cost: record unknown usage". A
`SpendRecord` with basis `unknown` therefore carries no token count and no cost — not a zero — and a
`reported` or `estimated` record always carries a cost.

**The budget decides, not the model.** Plan §7.3 puts the check before the call and the spend record
after it, and LIVE.02 must "refuse with `BUDGET_EXCEEDED` when the remaining $30 cannot cover it".
`BudgetState.covers` and `BudgetState.after_charge` are the pure decisions for those two moments.

Nothing here performs a call, reads a setting, reads a clock or holds a key. A live smoke and a
prompt-optimisation run are developer commands (plan §7.3), so these models only type what those
commands report, and no field can carry a credential or a prompt or response body.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import AwareDatetime, Field, model_validator

from .base import ModelIdentifier, PlainProse, PromptVersion, StrictModel
from .enums import ErrorCode, OperationStatus
from .ids import RunId
from .knowledge import ContractValidationError

#: A non-negative integer amount of micro-USD; the ledger's only money unit (plan §7.2).
#:
#: `strict=True` is the "no float" rule: a caller holding a dollar amount converts to integer
#: micro-USD once, with its own rounding decision, before the contract sees it, so no fractional
#: can be stored or summed.
MicroUsd = Annotated[int, Field(ge=0, strict=True)]

#: A non-negative whole token count, never a rate or an average.
TokenCount = Annotated[int, Field(ge=0, strict=True)]

#: Tokens in one million, the denominator a published per-million-token price is quoted against.
TOKENS_PER_MILLION: Final[int] = 1_000_000

#: Micro-USD in one US dollar: the integer unit the spend ledger records (plan §7.2).
MICRO_USD_PER_USD: Final[int] = 1_000_000


def micro_usd_for_tokens(*, tokens: int, price_micro_usd_per_million_tokens: int) -> int:
    """Price one token count at a published per-million-token price, in integer micro-USD.

    The arithmetic is exact integer arithmetic with an upward rounding step, so a cost estimate can
    never be smaller than the true price: rounding down would let a repeated small call slip under a
    remaining-budget check, which is the one thing a hard cap must not allow.

    Args:
        tokens: Whole token count the provider counted, or the estimate reserved before a call.
        price_micro_usd_per_million_tokens: Published price in micro-USD per one million tokens, for
            example 50 000 for $0.05 per million.

    Returns:
        The cost in whole micro-USD, rounded up, and exactly zero for a zero token count.

    Raises:
        ValueError: If either argument is negative. Both are counts of things that cannot be
            negative, and a negative price would silently turn into a credit.
    """
    if tokens < 0:
        raise ValueError(
            "token count cannot be negative; a negative charge would credit the ledger."
        )
    if price_micro_usd_per_million_tokens < 0:
        raise ValueError("price cannot be negative; a negative price would credit the ledger.")
    # Integer ceiling division: add one product minus one to round any remainder up, without float.
    product = tokens * price_micro_usd_per_million_tokens
    return -(-product // TOKENS_PER_MILLION)


class SpendBasis(StrEnum):
    """How one spend record's figures were obtained (plan §7.2 `spend_ledger`).

    Plan §7.2 fixes the three values for the ledger column, and Engine Spec §4.4 explains the third:
    a timed-out call may have cost money nobody counted, so it is recorded as unknown rather than
    zero.

    Attributes:
        REPORTED: The provider reported the cost (plan §7.2 `reported`; Engine Spec §4.4 "Store
            actual usage and cost when supplied").
        ESTIMATED: The runtime priced the provider's token counts at the published rate, because the
            provider reported tokens but no cost (plan §7.2 `estimated`).
        UNKNOWN: Neither the cost nor the token counts were reported (plan §7.2 `unknown`;
            Engine Spec §4.4 "record unknown usage"; T30). Never recorded as zero.
    """

    REPORTED = "reported"  # Plan §7.2; Engine Spec §4.4.
    ESTIMATED = "estimated"  # Plan §7.2.
    UNKNOWN = "unknown"  # Plan §7.2; Engine Spec §4.4; T30.


class SpendRecord(StrictModel):
    """One ledger row for one live model call (plan §7.2 `spend_ledger`; LIVE.02).

    It carries the run, model and token figures, the integer cost and the basis for that cost, and
    nothing else: no prompt text, no response text, no endpoint and no credential, so a ledger
    read, reported and exported without leaking content (IDD §9; D-06).

    Attributes:
        run_id: `run:<uuid7>` operation run the call belongs to.
        model: Provider model identifier recorded for provenance.
        basis: How the figures were obtained (plan §7.2).
        input_tokens: Prompt tokens, when a count exists. `None` when unknown, never zero.
        output_tokens: Completion tokens, when a count exists. `None` when unknown, never zero.
        cached_input_tokens: Cached prompt tokens, when the provider reports them (plan §7.2
            `cached`).
        cost_micro_usd: Integer micro-USD cost, or `None` when nothing was priced. Never a float.
        recorded_at: When the record was written, supplied by the caller's clock.
    """

    run_id: RunId
    model: ModelIdentifier
    basis: SpendBasis
    input_tokens: TokenCount | None = None
    output_tokens: TokenCount | None = None
    cached_input_tokens: TokenCount | None = None
    cost_micro_usd: MicroUsd | None = None
    recorded_at: AwareDatetime

    @model_validator(mode="after")
    def _basis_matches_its_figures(self) -> Self:
        """Require the recorded figures to agree with the stated basis.

        Returns:
            The validated record unchanged.

        Raises:
            ValueError: If an `unknown` record carries any token count or cost, if a `reported` or
                `estimated` record carries no cost, or if an `estimated` record lacks the token
                counts its estimate was priced from. Engine Spec §4.4 and T30 forbid recording
                unknown usage as zero, and LIVE.02 must be able to re-derive an estimate.
        """
        if self.basis is SpendBasis.UNKNOWN:
            figures = (self.input_tokens, self.output_tokens, self.cached_input_tokens)
            if self.cost_micro_usd is not None or any(figure is not None for figure in figures):
                raise ValueError(
                    "a spend record whose basis is unknown carries no token count and no cost; "
                    "Engine Spec §4.4 and T30 require unknown usage to stay unknown rather than be "
                    "recorded as a zero or an invented amount."
                )
            return self
        if self.cost_micro_usd is None:
            raise ValueError(
                f"a spend record whose basis is {self.basis.value} carries an integer "
                "cost_micro_usd; plan §7.2 makes the ledger the hard-cap source, so a priced call "
                "must record its price."
            )
        if self.basis is SpendBasis.ESTIMATED and (
            self.input_tokens is None or self.output_tokens is None
        ):
            raise ValueError(
                "an estimated spend record carries the prompt and completion token counts its "
                "estimate was priced from; plan §7.2 records the counts beside the cost so the "
                "estimate can be re-derived."
            )
        return self


class BudgetState(StrictModel):
    """The live spend ledger's cap, spend and remaining balance (plan §7.3; LIVE.02).

    Plan §7.3 makes the budget check happen "before the call and the spend record after it", and
    `ROLEWARD_LIVE_BUDGET_USD` defaults to 10 while this milestone's owner decision sets the cap
    at $30. The three figures are integers in micro-USD and the model keeps them consistent, so no
    caller has to trust an arithmetic convention: `remaining` is always `cap - spent`.

    Attributes:
        cap_micro_usd: Hard ceiling for the run or account, in micro-USD.
        spent_micro_usd: Total recorded spend, in micro-USD.
        remaining_micro_usd: `cap - spent`, in micro-USD; zero is a spend budget that is used up.
    """

    cap_micro_usd: MicroUsd
    spent_micro_usd: MicroUsd
    remaining_micro_usd: MicroUsd

    @model_validator(mode="after")
    def _balance_is_exact(self) -> Self:
        """Require the balance to be exactly the cap minus the spend.

        Returns:
            The validated budget unchanged.

        Raises:
            ValueError: If the spend exceeds the cap or the remaining figure was computed
                differently. Plan §7.2 makes the ledger the hard-cap source, so an inconsistent
                balance would let a call through after the cap was reached.
        """
        if self.spent_micro_usd > self.cap_micro_usd:
            raise ValueError(
                f"the ledger spent {self.spent_micro_usd} micro-USD against a {self.cap_micro_usd} "
                "cap; plan §7.3 forbids a call that exceeds the cap, so a budget in this state "
                "already broke the rule it exists to enforce."
            )
        expected = self.cap_micro_usd - self.spent_micro_usd
        if self.remaining_micro_usd != expected:
            raise ValueError(
                f"the remaining budget is {self.remaining_micro_usd} micro-USD but the cap minus "
                f"the spend is {expected}; LIVE.02 decides the next call from this figure, so it "
                "must be exactly the balance."
            )
        return self

    def covers(self, estimate_micro_usd: int) -> bool:
        """Report whether the remaining budget could pay one reserved estimate.

        Args:
            estimate_micro_usd: Conservative per-call estimate in integer micro-USD.

        Returns:
            True when the estimate fits the remaining balance. A zero remaining balance covers only
            a zero estimate, so a used-up budget stops the next call.
        """
        return estimate_micro_usd <= self.remaining_micro_usd

    def after_charge(self, cost_micro_usd: int) -> BudgetState:
        """Return the budget after one recorded charge, refusing a charge past the cap.

        Args:
            cost_micro_usd: Cost of the call that has just finished, in integer micro-USD.

        Returns:
            The new budget with the charge added to the spend and the balance reduced.

        Raises:
            ContractValidationError: With `BUDGET_EXCEEDED` when the charge does not fit the
                remaining balance. Plan §7.3 and LIVE.02 require the ledger to refuse rather than
                record a spend beyond the cap.
        """
        if cost_micro_usd > self.remaining_micro_usd:
            raise ContractValidationError(
                ErrorCode.BUDGET_EXCEEDED,
                f"charge of {cost_micro_usd} micro-USD exceeds the {self.remaining_micro_usd} "
                "micro-USD remaining; plan §7.3 bounds live spend by the ledger, so the call is "
                "refused rather than recorded beyond the cap.",
            )
        spent = self.spent_micro_usd + cost_micro_usd
        return BudgetState(
            cap_micro_usd=self.cap_micro_usd,
            spent_micro_usd=spent,
            remaining_micro_usd=self.cap_micro_usd - spent,
        )


class PromptVariant(StrictModel):
    """One labelled prompt version under live evaluation (plan §7.4; LIVE.04).

    Plan §7.4 evaluates "A bounded labelled set of planner/lesson/tutor/assessor cases with
    deterministic scorers, a variant manifest and a cost report", and a promoted version must either
    gain exact-key scripted responses for the offline suite or be recorded as live-only with the
    reason. A variant therefore names its prompt version and a short label a report can print.

    Attributes:
        version: Task prompt version, for example `assessor/v1` (plan §7.4).
        label: Short human label for the variant, unique inside one report.
        description: What the variant changes, one paragraph.
    """

    version: PromptVersion
    label: PlainProse
    description: PlainProse


class PromptVariantResult(StrictModel):
    """One variant's scored outcome and cost in a live optimisation run (plan §7.4).

    Scores are integer case counts, not a percentage or a model-generated quality number: plan §7.4
    uses "deterministic scorers" over a labelled set, and IDD §5.1 rejects invented confidence
    percentages, so a report compares counts of cases and their cost.

    Attributes:
        variant: The variant that was scored.
        cases: Number of labelled cases the run executed, at least one.
        passed: Cases whose deterministic scorer passed.
        spend_micro_usd: Integer micro-USD this variant consumed.
    """

    variant: PromptVariant
    cases: Annotated[int, Field(ge=1, strict=True)]
    passed: Annotated[int, Field(ge=0, strict=True)]
    spend_micro_usd: MicroUsd

    @model_validator(mode="after")
    def _passed_cases_are_a_subset(self) -> Self:
        """Require the passed count to be a subset of the executed cases.

        Returns:
            The validated result unchanged.

        Raises:
            ValueError: If `passed` exceeds `cases`. A report whose pass count exceeds the cases it
                ran cannot describe the run it claims.
        """
        if self.passed > self.cases:
            raise ValueError(
                f"{self.passed} of {self.cases} cases passed; plan §7.4 compares deterministic "
                "scorer counts, so a pass count above the executed cases cannot describe the run."
            )
        return self


class PromptOptimizationReport(StrictModel):
    """One prompt-optimisation run's comparison, promotion decision and cost (plan §7.4).

    Plan §7.4 makes the decision explicit — a promoted prompt is recorded with the reason, or the
    run stays live-only with one — and plan §7.3 requires every live path to stay inside the single
    $30 ledger. The report therefore carries the budget it spent against and the per-variant costs,
    and the model refuses a report whose per-variant costs exceed the ledger's total spend.

    Attributes:
        baseline: The variant the run compared against.
        candidates: The variants the run evaluated, at least one, each labelled once.
        promoted: The variant the run promoted, or `None` when nothing was promoted.
        decision: Why the run promoted nothing or promoted one candidate, one paragraph (plan §7.4).
        budget: Ledger state at the end of the run (plan §7.3).
    """

    baseline: PromptVariantResult
    candidates: tuple[PromptVariantResult, ...] = Field(min_length=1)
    promoted: PromptVariant | None = None
    decision: PlainProse
    budget: BudgetState

    @model_validator(mode="after")
    def _report_is_internally_consistent(self) -> Self:
        """Require distinct variants, a promoted variant that ran, and costs inside the ledger.

        Returns:
            The validated report unchanged.

        Raises:
            ValueError: If a variant version repeats, if `promoted` names a variant that did not
                run, or if the per-variant costs exceed the ledger's total spend. Plan §7.4 requires
                a variant manifest, so a promoted version must be one the run actually evaluated.
        """
        # Every evaluated version is listed once, so the comparison names distinct variants.
        results = (self.baseline, *self.candidates)
        versions = [result.variant.version for result in results]
        if len(set(versions)) != len(versions):
            raise ValueError(
                "a prompt-optimisation report evaluates each prompt version once; plan §7.4 "
                "records a variant manifest, so a repeated version would report one variant twice."
            )
        if self.promoted is not None and self.promoted.version not in set(versions):
            raise ValueError(
                f"promoted prompt {self.promoted.version} was not evaluated by this run; plan §7.4 "
                "allows a promotion only from the variants the run measured."
            )
        # One ledger covers smoke and optimisation, so the variants cannot outspend it.
        measured = sum(result.spend_micro_usd for result in results)
        if measured > self.budget.spent_micro_usd:
            raise ValueError(
                f"the variants report {measured} micro-USD of spend but the ledger recorded "
                f"{self.budget.spent_micro_usd}; plan §7.3 shares one ledger across smoke and "
                "optimisation, so the report cannot spend more than the ledger recorded."
            )
        return self


class LiveSmokeResult(StrictModel):
    """One bounded live smoke run's report (plan §7.3; LIVE.02).

    Plan §7.3 makes `live-smoke` a developer command, and LIVE.02 requires "a report with no key or
    prompt text". The report therefore names the model, the prompt version and the ledger figures it
    consumed, and its failures use the closed `ErrorCode` vocabulary; nothing here can carry a
    credential, a prompt body or a provider response.

    Attributes:
        model: Provider model the smoke called, recorded for provenance.
        prompt_version: Task prompt version the smoke exercised.
        status: Closed operation status of the run (Engine Spec §4.1).
        spend: The spend record the call produced (plan §7.2).
        budget: Ledger state after the call (plan §7.3).
        failures: Closed error codes the run hit, each once.
    """

    model: ModelIdentifier
    prompt_version: PromptVersion
    status: OperationStatus
    spend: SpendRecord
    budget: BudgetState
    failures: tuple[ErrorCode, ...] = ()

    @model_validator(mode="after")
    def _status_matches_its_failures(self) -> Self:
        """Require a failed smoke to name a cause and a complete one to name none.

        Returns:
            The validated result unchanged.

        Raises:
            ValueError: If the status is `failed` with no recorded error code, if a successful
                status carries one, or if a failure code repeats. Engine Spec §4.1 pairs a failed
                status with the error that caused it, and D-06 keeps the vocabulary closed.
        """
        if len(set(self.failures)) != len(self.failures):
            raise ValueError(
                "a live smoke records each failure code once; D-06 keeps the vocabulary closed, "
                "and a repeated code would report one refusal twice."
            )
        if self.status is OperationStatus.FAILED and not self.failures:
            raise ValueError(
                "a failed live smoke records the error code that caused it; Engine Spec §4.1 pairs "
                "a failed status with a typed failure, so a failure with no cause is not a result."
            )
        if self.status is OperationStatus.COMPLETE and self.failures:
            raise ValueError(
                "a complete live smoke records no failure code; Engine Spec §4.1 reserves failure "
                "codes for a run that did not complete."
            )
        return self

    @model_validator(mode="after")
    def _spend_matches_the_ledger(self) -> Self:
        """Require the recorded spend to be inside the ledger the report publishes.

        Returns:
            The validated result unchanged.

        Raises:
            ValueError: If the record's cost exceeds the ledger's total spend. Plan §7.3 records the
                spend after the call and checks the budget before it, so the report's two figures
                describe one call.
        """
        if self.spend.cost_micro_usd is None:
            return self
        if self.spend.cost_micro_usd > self.budget.spent_micro_usd:
            raise ValueError(
                f"the smoke spent {self.spend.cost_micro_usd} micro-USD but the ledger recorded "
                f"{self.budget.spent_micro_usd}; plan §7.3 makes the ledger the hard-cap source, "
                "the report must describe the spend the ledger holds."
            )
        return self
