"""The prompt-optimisation harness: labelled cases, deterministic scorers and ledger-backed cost.

Plan §7.4 asks for "a bounded labelled set of planner/lesson/tutor/assessor cases with deterministic
scorers, a variant manifest and a cost report", and ADR-013 decision 3 requires that only a variant
which improves the pass rate at acceptable cost becomes a new prompt version. This module is the
harness behind those words: it loads the labelled set from `evaluations/live`, runs every variant
through the injected `ModelGateway` seam, scores each case with one deterministic scorer and returns
the contract's `PromptOptimizationReport`. It is developer tooling (plan §7.3): nothing here is
reachable from a learner operation, and nothing here is imported by the engine's operation path.

Six rules shape it.

**A case is data, and no expectation is computed by a model.** The labelled set names held-back
cases, their exact request document and the expectations a scorer checks, and every expectation is a
literal in a committed file. The only documents a scorer reads come from the pinned `i2-i4` seed
corpus (`roleward.dev.fixtures.load_scenario`), so a cited span resolves against the corpus's own
passage record and the input document must render the excerpt it quotes.

**Scorers are deterministic and blind.** Each scorer is a pure function of the case and the response
document: no clock, no randomness, no provider and no second model. A scorer returns pass or fail
with one reason from a closed vocabulary, never a percentage and never a model judgement. That is
why there is no model-as-judge loop anywhere in the file: the response document is parsed against
the task's contract and then checked against the case's expectations, nothing else.

**Money is integer micro-USD and comes from the ledger.** The guard reserves the pass's worst-case
envelope before the first call, re-reads the shared ledger before every call and records each
completion's usage after it. A variant's `spend_micro_usd` is the ledger's own delta across that
variant — read, never computed from tokens — and `score_budget_honesty` refuses a figure that does
not equal the delta, so a scripted estimate can never stand in for a recorded spend (ADR-013).

**The gateway is injected and records nothing itself.** `run_optimization` receives a factory, so a
test supplies a deterministic double while the CLI supplies `ScriptedGateway` or LIVE.01's live
adapter. The harness records each completion exactly once: a validated result records the usage the
adapter reported, and a call that may already have been billed records an `unknown` row whose
ledger charge is the conservative per-call ceiling (T30). A gateway that also notified its own
listener would charge one completion twice, so the factory contract says it must report usage only.
A provider failure before any document is a failing case rather than an aborted pass: the case is
scored `provider_failure`, its possibly billed call stays unknown, and the comparison continues so
one bad response cannot hide the rest of the measurement.

**Nothing sensitive is logged, printed or reported.** The report carries variant versions and
labels, integer case counts, integer micro-USD and the operator's promotion paragraph. No prompt
text, no response text, no credential and no endpoint appears in a log line, a report field or the
command's stdout, and every case log line is a `key=value` record of closed values and a case label.

**Promotion is a recorded decision.** `PromotionDecision` carries the variant to promote and the
paragraph explaining it, or `None` and the reason nothing was promoted. The harness copies the
decision into the report and never infers it from a pass count, as plan §7.4 and ADR-013 require.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final, Literal, Self

from pydantic import Field, StringConstraints, ValidationError, model_validator

from roleward.adapters.llm.capabilities import DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS
from roleward.adapters.llm.live import LiveProviderError
from roleward.dev.fixtures import CorpusPack, ScenarioInputs, load_scenario
from roleward.engine.contracts.assessment import AssessorProposal
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.ids import PackId, RunId, SpanId
from roleward.engine.contracts.knowledge import ContractValidationError
from roleward.engine.contracts.live import (
    MICRO_USD_PER_USD,
    BudgetState,
    PromptOptimizationReport,
    PromptVariant,
    PromptVariantResult,
    SpendBasis,
    SpendRecord,
)
from roleward.engine.contracts.notebook import (
    Citation,
    CitationValidationState,
    Lesson,
    SourcePackRef,
    TutorProposal,
)
from roleward.engine.contracts.planning import (
    LearningObjective,
    PlanInputKind,
    PlanInputVersion,
    PlanProposal,
    RubricCriterionId,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import SourceSpan
from roleward.engine.ports.model_gateway import (
    MAX_EXTRACTION_CONTEXT_TOKENS,
    Capabilities,
    GenerationLimits,
    ModelGateway,
    ModelGatewayError,
    ModelResult,
    TutorStream,
)
from roleward.engine.runtime.errors import ProviderFailure
from roleward.engine.runtime.live_budget import (
    BudgetRefusedFailure,
    CallCeiling,
    LiveBudgetGuard,
    OpeningBalance,
    SpendLedger,
    SpendTotals,
    utc_now,
)
from roleward.engine.runtime.planning import (
    ActivityCandidate,
    ObjectiveCandidate,
    ScheduleRequest,
    schedule_plan,
)

_LOGGER = logging.getLogger(__name__)

#: Evaluations root this checkout's labelled set and frozen scenarios live under.
DEFAULT_EVALUATIONS_ROOT: Final[Path] = Path(__file__).resolve().parents[3] / "evaluations"

#: Directory (inside the evaluations root) that holds the labelled prompt-optimisation set.
LIVE_DIRECTORY: Final[str] = "live"

#: Manifest file naming the set's variants and cases, relative to :data:`LIVE_DIRECTORY`.
MANIFEST_FILENAME: Final[str] = "manifest.json"

#: Subdirectory (inside :data:`LIVE_DIRECTORY`) holding one JSON file per labelled case.
CASES_DIRECTORY: Final[str] = "cases"

#: Subdirectory (inside :data:`LIVE_DIRECTORY`) holding the response each case was recorded with.
RESPONSES_DIRECTORY: Final[str] = "responses"

#: Owner namespace the offline ledger double and the live pass are scoped to.
#:
#: A dedicated namespace keeps a developer run out of any account, exactly as `owner-live-smoke`
#: does for LIVE.02, and it is the owner whose cap the live ledger counts.
EVALUATION_OWNER: Final[str] = "owner-prompt-optimization"

#: Fixed run identifier of one optimisation pass, so a rerun appends to the same developer run.
EVALUATION_RUN_ID: Final[RunId] = "run:0190f3a0-0000-7000-8000-0000000000e1"

#: Model identifier the offline replay gateway reports; it never stands in for a provider model.
EVALUATION_MODEL: Final[str] = "evaluation-replay"

#: Completion-token ceiling one scored case may ask the pinned provider for.
#:
#: The engine's extraction ceiling (`MAX_EXTRACTION_OUTPUT_TOKENS`, 2,000) is right for extraction
#: and wrong for a reasoning model answering a whole plan: a live diagnostic of the pinned Deploy
#: model returned `finish_reason=length` with an empty visible `content` because its reasoning
#: channel had spent the entire 2,000-token budget. A scored case therefore asks for Deploy's
#: documented completion ceiling, which gives reasoning room and still bounds the worst case the
#: ledger reserves. Actual spend remains the provider's reported usage; this ceiling only prices an
#: unknown row, so a larger ceiling cannot spend money by itself.
EVALUATION_MAX_OUTPUT_TOKENS: Final[int] = DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS

#: Generation budget of one scored case.
#:
#: The context ceiling stays the engine's documented extraction ceiling, so one case can never ask
#: for an unbounded prompt, and `max_repairs` is zero because one labelled case measures exactly one
#: response. A repair is a second paid call the scorer would not see, so the runtime's repair rule
#: stays the runtime's; the harness pays for one answer per case and charges one ceiling for it.
EVALUATION_LIMITS: Final[GenerationLimits] = GenerationLimits(
    max_output_tokens=EVALUATION_MAX_OUTPUT_TOKENS,
    max_context_tokens=MAX_EXTRACTION_CONTEXT_TOKENS,
    max_repairs=0,
)

#: Record version pinned on the synthetic planning inputs the schedule scorer builds.
EVALUATION_INPUT_VERSION: Final[int] = 1

#: Plan identifier the schedule scorer mints; a fixed v7-shaped value keeps two runs identical.
EVALUATION_PLAN_ID: Final[str] = "plan:0190f3a0-0000-7000-8000-000000000000"

#: Zero opening balance for the offline ledger double.
#:
#: The real ledger starts from the measured LIVE.01 spend (ADR-013). An offline pass makes no
#: provider call, so charging that opening balance to a memory-only ledger would report spend that
#: never happened; a zero record is therefore the honest opening for the double, and only the CLI's
#: live path reads the shared ledger's real opening charge.
OFFLINE_OPENING_BALANCE: Final[OpeningBalance] = OpeningBalance(
    probe_input_tokens=0,
    probe_output_tokens=0,
    probe_cached_input_tokens=0,
    probe_cost_micro_usd=0,
    unmetered_calls=0,
    unmetered_input_tokens=0,
    unmetered_output_tokens=0,
    unmetered_charge_micro_usd=0,
)

#: The owner's $5.00 ceiling for one prompt-optimisation pass.
#:
#: ADR-013 decision 3 originally shared the $30 ledger cap with the optimization run; the amendment
#: of 2026-12-06 narrowed this pass alone to $5 and left every other live call (the smoke and the
#: live journey) on the unchanged $30 ledger. LIVE.04 is the run that spends it, and a live pass can
#: never exceed the balance the ledger holds: it stops at whichever is lower.
OPTIMIZATION_BUDGET_DEFAULT_USD: Final[Decimal] = Decimal("5")

#: The same default in integer micro-USD, the ledger's only money unit, derived from the one
#: decimal so the figure is written down once.
OPTIMIZATION_BUDGET_DEFAULT_MICRO_USD: Final[int] = int(
    OPTIMIZATION_BUDGET_DEFAULT_USD * MICRO_USD_PER_USD
)

#: Safe text the harness raises when its own figures contradict the ledger it read.
SPEND_MISMATCH_MESSAGE: Final[str] = (
    "the optimisation run reported a per-variant spend that is not the ledger's delta, so the "
    "report cannot describe what the ledger recorded"
)


class CaseTask(StrEnum):
    """The four prompt tasks plan §7.4 evaluates (plan §7.4 `Live evaluation`).

    Attributes:
        PLANNER: The planner, whose proposal the schedule feasibility scorer places.
        LESSON_MATERIALISER: The lesson materialiser, whose citations the exactness scorer resolves.
        TUTOR: The tutor, whose claim citations the support scorer checks.
        ASSESSOR: The assessor, whose criterion results the coverage scorer counts.
    """

    PLANNER = "planner"  # Plan §7.4 `planner/v1`.
    LESSON_MATERIALISER = "lesson-materialiser"  # Plan §7.4 `lesson-materialiser/v1`.
    TUTOR = "tutor"  # Plan §7.4 `tutor/v1`.
    ASSESSOR = "assessor"  # Plan §7.4 `assessor/v1`.


class Scorer(StrEnum):
    """The six deterministic properties ADR-013 decision 3 and LIVE.03 require.

    Five are per case and one is per variant: `BUDGET_HONESTY` compares a variant's reported spend
    with the ledger delta, so a case may never declare it.

    Attributes:
        SCHEMA_VALIDITY: The response parses as its task's contract (plan §7.4; ADR-013).
        REFERENCE_EXACTNESS: Every cited identifier resolves to a stored span of the pinned pack.
        SCHEDULE_FEASIBILITY: The planner's weeks never exceed capacity and the minute totals match.
        CITATION_SUPPORT: Every lesson or tutor citation's validation state is `validated`.
        CRITERION_COVERAGE: The assessor answers exactly one result per frozen criterion.
        BUDGET_HONESTY: A variant's spend is the ledger's own delta, never a computed figure.
    """

    SCHEMA_VALIDITY = "schema_validity"
    REFERENCE_EXACTNESS = "reference_exactness"
    SCHEDULE_FEASIBILITY = "schedule_feasibility"
    CITATION_SUPPORT = "citation_support"
    CRITERION_COVERAGE = "criterion_coverage"
    BUDGET_HONESTY = "budget_honesty"


class ScoreReason(StrEnum):
    """Closed vocabulary of why one scorer passed or failed a case (LIVE.03).

    A passing score carries `PASSED`; every other member names the one property that failed, so a
    failure is a typed reason rather than a percentage or free text.

    Attributes:
        PASSED: The property holds for this case.
        SCHEMA_INVALID: The document did not parse as the task's contract.
        REFERENCE_UNRESOLVED: A cited identifier does not resolve to a stored span of the pack.
        SCHEDULE_INFEASIBLE: A proposed activity does not fit the declared week capacities.
        CITATION_UNSUPPORTED: A citation's validation state is not `validated`.
        CRITERION_MISMATCH: The criterion results are not exactly one per frozen criterion.
        SPEND_MISMATCH: The reported spend is not the ledger delta the meter recorded.
        PROVIDER_FAILURE: The gateway failed before it produced a document, for example a live
            provider response the adapter refused. The case counts as a fail and the call is
            charged as unknown, so one bad response cannot abort the comparison silently.
    """

    PASSED = "passed"
    SCHEMA_INVALID = "schema_invalid"
    REFERENCE_UNRESOLVED = "reference_unresolved"
    SCHEDULE_INFEASIBLE = "schedule_infeasible"
    CITATION_UNSUPPORTED = "citation_unsupported"
    CRITERION_MISMATCH = "criterion_mismatch"
    SPEND_MISMATCH = "spend_mismatch"
    PROVIDER_FAILURE = "provider_failure"


@dataclass(frozen=True, slots=True)
class ScoreResult:
    """One case's (or one variant's) pass or fail with its typed reason.

    Attributes:
        scorer: The property that was checked.
        label: Case label, or the variant label for the per-variant budget check.
        passed: True only when the property held.
        reason: Closed reason; `PASSED` exactly when `passed` is True.
    """

    scorer: Scorer
    label: str
    passed: bool
    reason: ScoreReason

    def __post_init__(self) -> None:
        """Require the pass flag and the reason to agree.

        Raises:
            ValueError: If a passing score carries a failure reason or a failing score claims
                `PASSED`. A report counts passes from this flag, so the two must not disagree.
        """
        if self.passed and self.reason is not ScoreReason.PASSED:
            raise ValueError("a passing score carries the PASSED reason")
        if not self.passed and self.reason is ScoreReason.PASSED:
            raise ValueError("a failing score carries the reason that failed")


def _fail(scorer: Scorer, label: str, reason: ScoreReason) -> ScoreResult:
    """Build a failing score with one typed reason.

    Args:
        scorer: The property that failed.
        label: Case or variant label the score describes.
        reason: Closed failure reason; must not be `PASSED`.

    Returns:
        The failing score.
    """
    return ScoreResult(scorer=scorer, label=label, passed=False, reason=reason)


def _pass(scorer: Scorer, label: str) -> ScoreResult:
    """Build a passing score.

    Args:
        scorer: The property that held.
        label: Case or variant label the score describes.

    Returns:
        The passing score.
    """
    return ScoreResult(scorer=scorer, label=label, passed=True, reason=ScoreReason.PASSED)


class ScheduleExpectation(StrictModel):
    """The weekly capacity a planner case is scheduled against (Engine Spec §5.2).

    The planner proposes activities and minutes but assigns no weeks, so feasibility is decided by
    the engine's own deterministic placement (`schedule_plan`) over the capacity the journey
    declared. The figures are data, never a model's guess.

    Attributes:
        week_capacity_minutes: Effective minutes of each study week, one entry per week, at least
            one. Zero is allowed for a week the learner explicitly keeps free.
        total_cap_minutes: Hard ceiling for the whole plan, when the journey declares one.
    """

    week_capacity_minutes: Annotated[tuple[int, ...], Field(min_length=1)]
    total_cap_minutes: int | None = None

    @model_validator(mode="after")
    def _capacities_are_whole_non_negative_minutes(self) -> Self:
        """Require each week's capacity to be a whole, non-negative minute count.

        Returns:
            The validated expectation unchanged.

        Raises:
            ValueError: If a capacity is negative. A negative week cannot hold work, so the
                expectation would describe a journey no schedule can satisfy.
        """
        if any(minutes < 0 for minutes in self.week_capacity_minutes):
            raise ValueError(
                "a week capacity is a non-negative whole minute count; a negative week cannot "
                "hold any activity, so the expectation would describe an impossible journey"
            )
        if self.total_cap_minutes is not None and self.total_cap_minutes < 0:
            raise ValueError("a total cap is a non-negative whole minute count")
        return self


class EvaluationCase(StrictModel):
    """One labelled, held-back case of the prompt-optimisation set (plan §7.4; LIVE.03).

    A case names the task it exercises, the property its scorer checks, the exact request document
    the gateway is called with and the expectations the scorer compares the response against. The
    expectations are literals: `pack` names a frozen corpus pack, `schedule` states week capacities
    and `criteria` lists frozen rubric criteria, so no expectation is computed by a model.

    Attributes:
        case: Set-unique label, for example `lesson-references`.
        task: Prompt task the case exercises.
        scorer: Property the case's response is scored on.
        input: Request document the harness passes to the gateway as the prompt-ready context text.
        pack: Frozen source pack a reference or citation case resolves against, or `None`.
        schedule: Week capacities a planner case is scheduled against, or `None`.
        criteria: Frozen rubric criteria an assessor case must answer exactly once each, or `None`.
    """

    case: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]*$", max_length=64)]
    task: CaseTask
    scorer: Scorer
    input: Annotated[str, StringConstraints(min_length=1)]
    pack: SourcePackRef | None = None
    schedule: ScheduleExpectation | None = None
    criteria: tuple[RubricCriterionId, ...] | None = None

    @model_validator(mode="after")
    def _expectations_match_the_scorer(self) -> Self:
        """Require the expectation a case's scorer reads, and refuse a case for a variant property.

        Returns:
            The validated case unchanged.

        Raises:
            ValueError: If a case claims the per-variant budget check, if a reference or citation
                case carries no pinned pack or exercises a task without citations, if a schedule
                case carries no capacity or does not exercise the planner, or if a criterion case
                carries no frozen criteria or does not exercise the assessor. A case whose scorer
                cannot read anything would pass or fail vacuously.
        """
        if self.scorer is Scorer.BUDGET_HONESTY:
            raise ValueError(
                "budget honesty compares one variant's spend with the ledger delta, so it belongs "
                "to the variant and no single case may claim it (LIVE.03)"
            )
        if self.scorer in {Scorer.REFERENCE_EXACTNESS, Scorer.CITATION_SUPPORT}:
            if self.pack is None:
                raise ValueError(
                    f"case {self.case!r} scores citations, so it names the frozen pack its "
                    "identifiers must resolve against"
                )
            if self.task not in {CaseTask.LESSON_MATERIALISER, CaseTask.TUTOR}:
                raise ValueError(
                    f"case {self.case!r} scores a citation, and only the lesson materialiser and "
                    "the tutor return one (plan §7.4)"
                )
        if self.scorer is Scorer.SCHEDULE_FEASIBILITY:
            if self.schedule is None:
                raise ValueError(
                    f"case {self.case!r} scores schedule feasibility, so it states the week "
                    "capacities the plan is placed against"
                )
            if self.task is not CaseTask.PLANNER:
                raise ValueError(
                    f"case {self.case!r} scores schedule feasibility, and only the planner "
                    "proposes activities and minutes (plan §7.4)"
                )
        if self.scorer is Scorer.CRITERION_COVERAGE:
            if not self.criteria:
                raise ValueError(
                    f"case {self.case!r} scores criterion coverage, so it lists the frozen "
                    "criteria the assessor must answer exactly once each"
                )
            if self.task is not CaseTask.ASSESSOR:
                raise ValueError(
                    f"case {self.case!r} scores criterion coverage, and only the assessor "
                    "returns one result per criterion (plan §7.4)"
                )
        return self


class PromotionDecision(StrictModel):
    """The one promotion decision a run records (plan §7.4; ADR-013 decision 3).

    Plan §7.4 makes the decision explicit and ADR-013 forbids inferring it from a pass count, so it
    is an input to the run rather than an output: the operator names the variant to promote and
    writes why, or writes why nothing is promoted.

    Attributes:
        promoted: The candidate variant this run promotes, or `None` when it promotes nothing.
        decision: One paragraph explaining the promotion or the reason for none.
    """

    promoted: PromptVariant | None = None
    decision: Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

    @model_validator(mode="after")
    def _decision_is_a_paragraph(self) -> Self:
        """Require the decision text to be a single non-empty paragraph.

        Returns:
            The validated decision unchanged.

        Raises:
            ValueError: If the text is blank or carries a line break. The report's `decision` is
                plain prose (plan §7.4), and a second line could open a Markdown block.
        """
        if not self.decision.strip():
            raise ValueError("a promotion decision states why a variant was or was not promoted")
        if "\n" in self.decision or "\r" in self.decision:
            raise ValueError("a promotion decision is one paragraph of plain prose")
        return self


class EvaluationSetError(ValueError):
    """The labelled set is missing, malformed or does not describe the frozen corpus.

    It is a developer defect rather than a learner-facing failure: a case that names a pack the
    corpus does not hold, a missing recorded response or a duplicate label means the set was edited
    without the corpus it is built from, so the harness refuses instead of scoring around it.
    """


@dataclass(frozen=True, slots=True)
class CaseSet:
    """The loaded labelled set: variants, cases, recordings and the pinned corpus spans.

    Attributes:
        evaluations_root: Evaluations root the set was read from.
        live_directory: Directory holding the manifest, cases and responses.
        set_version: Version of the set's manifest shape; only `1` exists.
        corpus_id: Frozen scenario the cases are built from, for example `i2-i4`.
        variants: Variant manifest, at least one, each version and label once.
        cases: Held-back cases, at least one, each label once.
        recordings: Response document each case was recorded with, keyed by case label.
        packs: Stored spans of each pinned corpus pack, keyed by `(pack_id, version)`.
    """

    evaluations_root: Path
    live_directory: Path
    set_version: int
    corpus_id: str
    variants: tuple[PromptVariant, ...]
    cases: tuple[EvaluationCase, ...]
    recordings: Mapping[str, object]
    packs: Mapping[tuple[PackId, int], Mapping[SpanId, SourceSpan]]

    def case(self, label: str) -> EvaluationCase:
        """Return one case by its set-unique label.

        Args:
            label: Case label as the manifest names it.

        Returns:
            The labelled case.

        Raises:
            EvaluationSetError: If no case carries the label.
        """
        for case in self.cases:
            if case.case == label:
                return case
        raise EvaluationSetError(f"the labelled set holds no case named {label!r}")

    def recording(self, case: EvaluationCase) -> object:
        """Return the response document recorded for one case.

        Args:
            case: Labelled case whose recording is replayed.

        Returns:
            The decoded JSON value the case was recorded with.

        Raises:
            EvaluationSetError: If the set holds no recording for the case, so a replay can never
                answer with another case's response.
        """
        document = self.recordings.get(case.case)
        if document is None:
            raise EvaluationSetError(
                f"the labelled set holds no recorded response for case {case.case!r}"
            )
        return document

    def variant(self, label: str) -> PromptVariant:
        """Return one variant by its set-unique label.

        Args:
            label: Variant label as the manifest names it.

        Returns:
            The variant from the manifest.

        Raises:
            EvaluationSetError: If no variant carries the label.
        """
        for variant in self.variants:
            if variant.label == label:
                return variant
        raise EvaluationSetError(f"the labelled set holds no variant named {label!r}")

    def spans_for(self, case: EvaluationCase) -> Mapping[SpanId, SourceSpan]:
        """Return the stored spans of the frozen pack one case pins.

        Args:
            case: Labelled case naming a pack.

        Returns:
            The pack's stored spans keyed by span identifier.

        Raises:
            EvaluationSetError: If the case pins no pack, or names a pack and version the frozen
                corpus does not hold. There is no fallback to another pack.
        """
        if case.pack is None:
            raise EvaluationSetError(f"case {case.case!r} pins no source pack")
        spans = self.packs.get((case.pack.pack_id, case.pack.version))
        if spans is None:
            raise EvaluationSetError(
                f"case {case.case!r} pins {case.pack.pack_id} version {case.pack.version}, and "
                f"the frozen {self.corpus_id} corpus holds no such pack"
            )
        return spans


class _Manifest(StrictModel):
    """Shape of `evaluations/live/manifest.json`: the set's variant manifest and case index.

    Attributes:
        set_version: Version of the manifest shape; only `1` exists.
        description: Reviewer note explaining the set; JSON has no comments.
        corpus: Frozen scenario directory name the cases are built from.
        variants: The variant manifest the run compares, at least one.
        cases: Case files, relative to the live directory, at least one.
    """

    set_version: Literal[1]
    description: Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]
    corpus: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]*$")]
    variants: Annotated[tuple[PromptVariant, ...], Field(min_length=1)]
    cases: Annotated[tuple[str, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def _variants_and_cases_are_named_once(self) -> Self:
        """Require distinct variant versions and labels and distinct case paths.

        Returns:
            The validated manifest unchanged.

        Raises:
            ValueError: If two variants share a version or a label, or a case path repeats. The
                report compares each prompt version once (plan §7.4), and a repeated case file
                would count one case twice.
        """
        versions = [variant.version for variant in self.variants]
        if len(set(versions)) != len(versions):
            raise ValueError(
                "the variant manifest declares each prompt version once; plan §7.4 records one "
                "result per variant, so a repeated version would report one prompt twice"
            )
        labels = [variant.label for variant in self.variants]
        if len(set(labels)) != len(labels):
            raise ValueError("the variant manifest declares each variant label once")
        if len(set(self.cases)) != len(self.cases):
            raise ValueError("the case index names each case file once")
        return self


def load_case_set(evaluations_root: Path | None = None) -> CaseSet:
    """Read the labelled set, its recorded responses and the frozen corpus spans.

    Args:
        evaluations_root: Evaluations root holding `live/` and `scenarios/`; `None` means this
            checkout's `evaluations/` directory.

    Returns:
        The loaded set with every case, its recording and the stored spans of every pinned pack.

    Raises:
        EvaluationSetError: If the manifest, a case file or a recording is missing or malformed, a
            label repeats, a case pins a pack the corpus does not hold, or a pack-pinned case's
            request renders none of that pack's stored passages.
        FixtureError: If the frozen scenario itself is missing or no longer matches its manifest,
            which is a fixture defect rather than a set defect.
    """
    root = DEFAULT_EVALUATIONS_ROOT if evaluations_root is None else evaluations_root
    live_directory = root / LIVE_DIRECTORY
    manifest = _read_manifest(live_directory)
    scenario = load_scenario(manifest.corpus, root=root)
    packs = _pack_spans(scenario)
    cases = tuple(_read_case(live_directory, entry) for entry in manifest.cases)
    _require_unique_case_labels(cases)
    recordings = {case.case: _read_recording(live_directory, case) for case in cases}
    # A pack-pinned case must render at least one stored passage, or its request could never have
    # contained the identifier its response is expected to cite.
    for case in cases:
        if case.pack is not None:
            _require_input_renders_a_passage(live_directory, case, packs)
    return CaseSet(
        evaluations_root=root,
        live_directory=live_directory,
        set_version=manifest.set_version,
        corpus_id=manifest.corpus,
        variants=manifest.variants,
        cases=cases,
        recordings=recordings,
        packs=packs,
    )


def _read_manifest(live_directory: Path) -> _Manifest:
    """Read and validate the set's manifest.

    Args:
        live_directory: Directory holding `manifest.json`.

    Returns:
        The validated manifest.

    Raises:
        EvaluationSetError: If the manifest is absent or is not the documented shape. A malformed
            manifest is a set defect, and no path is guessed without it.
    """
    path = live_directory / MANIFEST_FILENAME
    if not path.is_file():
        raise EvaluationSetError(f"the labelled set has no manifest at {path}")
    try:
        return _Manifest.model_validate_json(path.read_bytes())
    except ValidationError as error:
        raise EvaluationSetError(f"{path.name} is not the documented set manifest") from error


def _read_case(live_directory: Path, entry: str) -> EvaluationCase:
    """Read and validate one case file named by the manifest.

    Args:
        live_directory: Directory the case path is relative to.
        entry: Manifest case path, written with forward slashes inside `cases/`.

    Returns:
        The validated case.

    Raises:
        EvaluationSetError: If the path escapes the live directory, the file is absent or the
            document is not the documented case shape.
    """
    path = _inside_live_directory(live_directory, entry)
    try:
        return EvaluationCase.model_validate_json(path.read_bytes())
    except ValidationError as error:
        raise EvaluationSetError(f"{entry} is not a documented evaluation case") from error


def _read_recording(live_directory: Path, case: EvaluationCase) -> object:
    """Read the response document recorded for one case.

    Args:
        live_directory: Directory holding the `responses/` subdirectory.
        case: Case whose recording is read.

    Returns:
        The decoded JSON value; the offline replay gateway validates it as provider output.

    Raises:
        EvaluationSetError: If the recording is absent or is not a JSON document. A recording that
            cannot be decoded could never stand in for a response.
    """
    path = live_directory / RESPONSES_DIRECTORY / f"{case.case}.json"
    if not path.is_file():
        raise EvaluationSetError(
            f"case {case.case!r} has no recorded response at {path.relative_to(live_directory)}"
        )
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise EvaluationSetError(
            f"case {case.case!r} has a recorded response that is not a JSON document"
        ) from error


def _inside_live_directory(live_directory: Path, entry: str) -> Path:
    """Resolve one manifest path inside the live directory without allowing an escape.

    Args:
        live_directory: Directory the path is relative to.
        entry: Manifest path written with forward slashes.

    Returns:
        The absolute path of the named file.

    Raises:
        EvaluationSetError: If the path is absolute, carries `..` or a backslash, or resolves
            outside the live directory. A case file is repository data, not a file to guess at.
    """
    if "\\" in entry or entry.startswith("/"):
        raise EvaluationSetError(f"{entry!r} is not a relative forward-slash path")
    path = (live_directory / entry).resolve()
    if not path.is_relative_to(live_directory.resolve()):
        raise EvaluationSetError(f"{entry!r} resolves outside the live evaluation directory")
    return path


def _require_unique_case_labels(cases: Sequence[EvaluationCase]) -> None:
    """Require each case label in one set exactly once.

    Args:
        cases: Cases read from the manifest.

    Raises:
        EvaluationSetError: If two cases share a label. A recording is looked up by label, so a
            duplicate would score one case with another case's response.
    """
    labels = [case.case for case in cases]
    duplicates = sorted({label for label in labels if labels.count(label) > 1})
    if duplicates:
        raise EvaluationSetError(f"the labelled set names {', '.join(duplicates)} more than once")


def _pack_spans(
    scenario: ScenarioInputs,
) -> Mapping[tuple[PackId, int], Mapping[SpanId, SourceSpan]]:
    """Index every frozen corpus pack's stored spans by pack identifier and version.

    Args:
        scenario: Verified typed inputs of the `i2-i4` corpus.

    Returns:
        Stored spans of each pack, keyed by `(pack_id, version)`. The spans are the passages the
        pack's coverage facets name, so a citation resolves against the pack that selected it.

    Raises:
        EvaluationSetError: If the corpus carries no objective corpus, or a pack names a passage
            the citation manifest does not store, so a pack would promise a span nobody can resolve.
    """
    corpus = scenario.corpus
    if corpus is None:
        raise EvaluationSetError(
            f"the {scenario.scenario_id} scenario carries no objective corpus, so no pack or "
            "passage can be resolved"
        )
    packs: dict[tuple[PackId, int], Mapping[SpanId, SourceSpan]] = {}
    for entry in corpus.packs:
        spans = _pack_passages(scenario, entry)
        packs[(entry.pack.id, entry.pack.version)] = spans
    return packs


def _pack_passages(scenario: ScenarioInputs, entry: CorpusPack) -> Mapping[SpanId, SourceSpan]:
    """Collect the stored spans one corpus pack's coverage facets name.

    Args:
        scenario: Verified typed inputs of the corpus.
        entry: One corpus pack and its objective.

    Returns:
        The pack's passages keyed by span identifier.

    Raises:
        EvaluationSetError: If a facet names a passage the citation manifest does not store.
    """
    spans: dict[SpanId, SourceSpan] = {}
    for facet in entry.pack.coverage.facets:
        for span_id in facet.passage_ids:
            passage = scenario.passages.get(span_id)
            if passage is None:
                raise EvaluationSetError(
                    f"pack {entry.pack.id} names {span_id}, and the citation manifest stores no "
                    "such passage"
                )
            spans[span_id] = passage
    return spans


def _require_input_renders_a_passage(
    live_directory: Path,
    case: EvaluationCase,
    packs: Mapping[tuple[PackId, int], Mapping[SpanId, SourceSpan]],
) -> None:
    """Require a pack-pinned case's request document to render one stored passage.

    Args:
        live_directory: Directory the case was read from, for the problem description.
        case: Case naming a pinned pack.
        packs: Stored spans of every corpus pack.

    Raises:
        EvaluationSetError: If the case pins an unknown pack, or its input renders neither the
            identifier nor the JSON-quoted excerpt of any stored passage. A request that never
            showed a passage cannot be the source of a citation to it.
    """
    if case.pack is None:
        return
    spans = packs.get((case.pack.pack_id, case.pack.version))
    if spans is None:
        raise EvaluationSetError(
            f"case {case.case!r} pins {case.pack.pack_id} version {case.pack.version}, and the "
            "frozen corpus holds no such pack"
        )
    rendered = [
        span
        for span in spans.values()
        if span.snapshot_id in case.input
        and json.dumps(span.excerpt, ensure_ascii=False) in case.input
    ]
    if not rendered:
        raise EvaluationSetError(
            f"the request of case {case.case!r} renders no stored passage of "
            f"{case.pack.pack_id} under {live_directory.name}/{CASES_DIRECTORY}"
        )


def output_contract(task: CaseTask) -> type[StrictModel]:
    """Return the strict proposal model one task's response must parse as.

    Args:
        task: Prompt task the case exercises.

    Returns:
        The task's output model: `PlanProposal`, `Lesson`, `TutorProposal` or `AssessorProposal`.

    Notes:
        The lesson materialiser's scripted schema name is `Lesson`, and its model is the notebook
        contract of that name; the mapping is closed so no task can be scored against another task's
        contract.
    """
    return _CONTRACTS[task]


#: The one strict proposal model each task's response is validated against (plan §7.4).
_CONTRACTS: Final[Mapping[CaseTask, type[StrictModel]]] = {
    CaseTask.PLANNER: PlanProposal,
    CaseTask.LESSON_MATERIALISER: Lesson,
    CaseTask.TUTOR: TutorProposal,
    CaseTask.ASSESSOR: AssessorProposal,
}


def _parse[ContractT: StrictModel](
    contract: type[ContractT], payload: object | None
) -> ContractT | None:
    """Validate one response document against a task contract, refusing a non-document.

    Args:
        contract: Strict proposal model the document must satisfy.
        payload: Decoded JSON value, or `None` when the gateway refused the response.

    Returns:
        The validated proposal, or `None` when there is no document or it does not validate. The
        pydantic error echoes input values, so it is discarded rather than returned or logged.
    """
    if not isinstance(payload, dict):
        return None
    try:
        return contract.model_validate(payload)
    except ValidationError:
        return None


def score_schema_validity(case: EvaluationCase, payload: object | None) -> ScoreResult:
    """Score whether the response parses as its task's contract (plan §7.4; ADR-013).

    Args:
        case: Labelled case whose task selects the contract.
        payload: Decoded response document, or `None` when the gateway refused it.

    Returns:
        `PASSED` when the document validates against the task's strict model, otherwise
        `SCHEMA_INVALID`. Strict models refuse an unknown, missing or mistyped field, so a malformed
        document cannot pass by being close enough.
    """
    if _parse(output_contract(case.task), payload) is None:
        return _fail(Scorer.SCHEMA_VALIDITY, case.case, ScoreReason.SCHEMA_INVALID)
    return _pass(Scorer.SCHEMA_VALIDITY, case.case)


def score_reference_exactness(
    case: EvaluationCase, payload: object | None, span_index: Mapping[SpanId, SourceSpan]
) -> ScoreResult:
    """Score whether every cited identifier resolves to a stored span of the pinned pack.

    Args:
        case: Case naming the pinned pack and the task that returns citations.
        payload: Decoded response document, or `None`.
        span_index: Stored spans of the case's pinned pack, keyed by span identifier.

    Returns:
        `PASSED` when each citation names the pack and version the case pinned, a stored span and
        its own snapshot, a non-empty claim span inside the returned text, and a display locator
        the stored passage states; otherwise `REFERENCE_UNRESOLVED`.

    Notes:
        A reference case must cite at least one passage: a response that cites nothing cannot
        demonstrate exactness, so it fails rather than passing vacuously.
    """
    citations = _citations(case, payload)
    if citations is None or not citations:
        return _fail(Scorer.REFERENCE_EXACTNESS, case.case, ScoreReason.REFERENCE_UNRESOLVED)
    for citation in citations:
        passage = span_index.get(citation.span_id)
        if passage is None:
            return _fail(Scorer.REFERENCE_EXACTNESS, case.case, ScoreReason.REFERENCE_UNRESOLVED)
        expected = _citation_references(case, citation, passage)
        if not expected:
            return _fail(Scorer.REFERENCE_EXACTNESS, case.case, ScoreReason.REFERENCE_UNRESOLVED)
    return _pass(Scorer.REFERENCE_EXACTNESS, case.case)


def _citation_references(case: EvaluationCase, citation: _Citation, passage: SourceSpan) -> bool:
    """Report whether one citation resolves exactly against one stored passage.

    Args:
        case: Case whose request document and pinned pack the citation must agree with.
        citation: Normalised lesson citation or tutor claim reference.
        passage: Stored span the citation names.

    Returns:
        True when the snapshot, pack, locator and claim offsets all agree with the stored record
        and the request that produced the response rendered the passage. False otherwise.
    """
    if case.pack is None:
        return False
    # A lesson citation states its pack explicitly, so an identifier from another pack is a
    # reference to something the request never permitted. A tutor claim states no pack.
    if citation.pack_id is not None and (
        citation.pack_id != case.pack.pack_id or citation.pack_version != case.pack.version
    ):
        return False
    # A lesson citation states its snapshot; a tutor claim leaves that resolution to the runtime.
    if citation.snapshot_id is not None and citation.snapshot_id != passage.snapshot_id:
        return False
    # A locator is display text a reader trusts: a restated locator is not the stored address.
    if passage.locator is not None and citation.display_locator != passage.locator:
        return False
    if citation.claim_start >= citation.claim_end:
        return False
    if citation.claim_end > len(citation.claim_text):
        return False
    if not citation.claim_text[citation.claim_start : citation.claim_end].strip():
        return False
    # The request must have rendered the passage: a citation to text it never showed is invented.
    return (
        passage.snapshot_id in case.input
        and json.dumps(passage.excerpt, ensure_ascii=False) in case.input
    )


def score_schedule_feasibility(
    case: EvaluationCase,
    payload: object | None,
    span_index: Mapping[SpanId, SourceSpan] | None = None,
) -> ScoreResult:
    """Score whether a planner proposal fits the week capacities the case declares.

    Args:
        case: Planner case carrying the week capacities and total cap.
        payload: Decoded planner proposal, or `None`.
        span_index: Unused; present so every case scorer shares one call shape. The schedule
            scorer reads no passage and needs no pinned pack.

    Returns:
        `PASSED` when the engine's deterministic placement schedules every proposed activity, no
        week exceeds its capacity, the scheduled minutes equal the proposed minutes and the total
        capacity the plan reports equals the capacities the case declared. Otherwise
        `SCHEDULE_INFEASIBLE`.

    Notes:
        The placement is `roleward.engine.runtime.planning.schedule_plan`, the same pure function
        the plan generation path uses, so the harness never keeps a second scheduling rule. An
        activity that cannot be placed is deferred with a typed reason, which this scorer treats
        as infeasible rather than as a plan with a gap.
    """
    proposal = _parse(PlanProposal, payload)
    if proposal is None or case.schedule is None:
        return _fail(Scorer.SCHEDULE_FEASIBILITY, case.case, ScoreReason.SCHEDULE_INFEASIBLE)
    request = _schedule_request(case, proposal)
    try:
        placement = schedule_plan(request)
    except ContractValidationError:
        # A duplicate key, unknown reference, cycle or blank text is a proposal no schedule holds.
        return _fail(Scorer.SCHEDULE_FEASIBILITY, case.case, ScoreReason.SCHEDULE_INFEASIBLE)
    proposed_minutes = sum(activity.minutes for activity in proposal.activities)
    declared_capacity = sum(case.schedule.week_capacity_minutes)
    if placement.deferred_activities:
        return _fail(Scorer.SCHEDULE_FEASIBILITY, case.case, ScoreReason.SCHEDULE_INFEASIBLE)
    if not placement.schedule.feasible:
        return _fail(Scorer.SCHEDULE_FEASIBILITY, case.case, ScoreReason.SCHEDULE_INFEASIBLE)
    if placement.schedule.scheduled_minutes != proposed_minutes:
        return _fail(Scorer.SCHEDULE_FEASIBILITY, case.case, ScoreReason.SCHEDULE_INFEASIBLE)
    if placement.schedule.total_capacity_minutes != declared_capacity:
        return _fail(Scorer.SCHEDULE_FEASIBILITY, case.case, ScoreReason.SCHEDULE_INFEASIBLE)
    if any(
        load.scheduled_minutes > load.capacity_minutes for load in placement.schedule.week_loads
    ):
        return _fail(Scorer.SCHEDULE_FEASIBILITY, case.case, ScoreReason.SCHEDULE_INFEASIBLE)
    return _pass(Scorer.SCHEDULE_FEASIBILITY, case.case)


def _schedule_request(case: EvaluationCase, proposal: PlanProposal) -> ScheduleRequest:
    """Build the scheduler request one planner proposal and one case capacity describe.

    Args:
        case: Case carrying the week capacities and total cap.
        proposal: Validated planner proposal, whose keys become canonical identifiers.

    Returns:
        The request `schedule_plan` places. Identifiers are minted deterministically from the
        proposal's own order, so two runs of the same proposal produce the same plan.

    Raises:
        ValueError: If the case carries no schedule expectation, which the case model already
            refuses on construction.
    """
    expectation = case.schedule
    if expectation is None:
        raise ValueError("a schedule case carries the week capacities it is placed against")
    # Objectives bind each proposal key to the canonical record the scheduler needs; the key is a
    # slug, so `objective:<key>` is a valid canonical identifier.
    objectives = tuple(
        ObjectiveCandidate(
            key=objective.key,
            objective=LearningObjective(
                id=f"objective:{objective.key}",
                target_id=objective.target_id,
                observable_action=objective.observable_action,
                depth=objective.depth,
                essential=objective.essential,
                evidence_criteria=objective.criteria,
                version=EVALUATION_INPUT_VERSION,
            ),
        )
        for objective in proposal.objectives
    )
    # Declaration order is the caller's priority rank, which the scheduler uses before the key, so
    # the placement depends on the proposal alone and never on a set iteration.
    activities = tuple(
        ActivityCandidate(
            key=activity.key,
            id=_minted_identifier("activity", position),
            title=activity.title,
            activity_type=activity.activity_type,
            objective_keys=activity.objective_keys,
            minutes=activity.minutes,
            deliverable=activity.deliverable,
            rationale=activity.rationale,
            priority=position,
            depends_on_keys=activity.depends_on_keys,
        )
        for position, activity in enumerate(proposal.activities, start=1)
    )
    return ScheduleRequest(
        plan_id=EVALUATION_PLAN_ID,
        plan_version=EVALUATION_INPUT_VERSION,
        input_versions=(
            PlanInputVersion(kind=PlanInputKind.CONSTRAINTS, version=EVALUATION_INPUT_VERSION),
        ),
        objectives=objectives,
        activities=activities,
        week_capacity_minutes=expectation.week_capacity_minutes,
        total_cap_minutes=expectation.total_cap_minutes,
    )


def _minted_identifier(prefix: str, position: int) -> str:
    """Mint one deterministic identifier for the schedule scorer.

    Args:
        prefix: Instance identifier prefix, for example `activity`.
        position: One-based position of the item in the proposal.

    Returns:
        A lowercase UUIDv7-shaped identifier with a fixed low nibble range, so two runs of the same
        proposal mint the same value and no clock or random source is read (D-04 instance grammar).
    """
    return f"{prefix}:0190f3a0-0000-7000-8000-{position:012x}"


def score_citation_support(
    case: EvaluationCase, payload: object | None, span_index: Mapping[SpanId, SourceSpan]
) -> ScoreResult:
    """Score whether every lesson or tutor citation's validation state is `validated`.

    Args:
        case: Case naming the pinned pack and the task that returns citations.
        payload: Decoded response document, or `None`.
        span_index: Stored spans of the case's pinned pack.

    Returns:
        `PASSED` when every citation the response returns states the validated state and resolves
        to a stored span of the pack; otherwise `CITATION_UNSUPPORTED`.

    Notes:
        A lesson citation carries the runtime's verdict, so this scorer reads it. A tutor proposal
        carries no verdict (LKRES §7 mints one after resolving the claim), so its validated state is
        the runtime's own check: the span resolves and the claim addresses non-empty answer text.
    """
    citations = _citations(case, payload)
    if citations is None or not citations:
        return _fail(Scorer.CITATION_SUPPORT, case.case, ScoreReason.CITATION_UNSUPPORTED)
    for citation in citations:
        passage = span_index.get(citation.span_id)
        if passage is None:
            return _fail(Scorer.CITATION_SUPPORT, case.case, ScoreReason.CITATION_UNSUPPORTED)
        # The validated state rests on a claim the response actually states: an out-of-range or
        # whitespace-only claim span addresses nothing a passage could support.
        if not _claim_text(citation).strip():
            return _fail(Scorer.CITATION_SUPPORT, case.case, ScoreReason.CITATION_UNSUPPORTED)
        # A lesson citation carries the runtime's verdict; a tutor claim carries none, so its
        # resolved span and non-empty claim are the validated state the runtime would mint.
        if citation.validation is not None and citation.validation is not (
            CitationValidationState.VALIDATED
        ):
            return _fail(Scorer.CITATION_SUPPORT, case.case, ScoreReason.CITATION_UNSUPPORTED)
    return _pass(Scorer.CITATION_SUPPORT, case.case)


def score_criterion_coverage(
    case: EvaluationCase,
    payload: object | None,
    span_index: Mapping[SpanId, SourceSpan] | None = None,
) -> ScoreResult:
    """Score whether the assessor answers exactly one result per frozen criterion.

    Args:
        case: Assessor case listing the frozen rubric criteria.
        payload: Decoded assessor proposal, or `None`.
        span_index: Unused; present so every case scorer shares one call shape.

    Returns:
        `PASSED` when each frozen criterion appears exactly once in the criterion results and no
        result names a criterion the case did not freeze; otherwise `CRITERION_MISMATCH`.
    """
    proposal = _parse(AssessorProposal, payload)
    if proposal is None or not case.criteria:
        return _fail(Scorer.CRITERION_COVERAGE, case.case, ScoreReason.CRITERION_MISMATCH)
    frozen = set(case.criteria)
    answered = [result.criterion_id for result in proposal.criterion_results]
    if len(answered) != len(frozen):
        return _fail(Scorer.CRITERION_COVERAGE, case.case, ScoreReason.CRITERION_MISMATCH)
    if set(answered) != frozen:
        return _fail(Scorer.CRITERION_COVERAGE, case.case, ScoreReason.CRITERION_MISMATCH)
    if len(set(answered)) != len(answered):
        return _fail(Scorer.CRITERION_COVERAGE, case.case, ScoreReason.CRITERION_MISMATCH)
    return _pass(Scorer.CRITERION_COVERAGE, case.case)


def score_budget_honesty(
    *,
    label: str,
    recorded_micro_usd: int,
    ledger_before_micro_usd: int,
    ledger_after_micro_usd: int,
) -> ScoreResult:
    """Score whether one variant's reported spend is the ledger's own delta.

    Args:
        label: Variant label the score describes.
        recorded_micro_usd: Spend the run reports for this variant, in integer micro-USD.
        ledger_before_micro_usd: Ledger accounting spend read before the variant's first call.
        ledger_after_micro_usd: Ledger accounting spend read after the variant's last call.

    Returns:
        `PASSED` when the recorded figure equals `after - before` and that delta is not negative;
        otherwise `SPEND_MISMATCH`.

    Notes:
        This is the check that keeps a token-based estimate from standing in for a recorded spend:
        the figure the report carries must be the ledger delta, including the conservative charge a
        `unknown` row attracts, rather than a number the harness computed.
    """
    if min(recorded_micro_usd, ledger_before_micro_usd, ledger_after_micro_usd) < 0:
        return _fail(Scorer.BUDGET_HONESTY, label, ScoreReason.SPEND_MISMATCH)
    delta = ledger_after_micro_usd - ledger_before_micro_usd
    if delta < 0 or recorded_micro_usd != delta:
        return _fail(Scorer.BUDGET_HONESTY, label, ScoreReason.SPEND_MISMATCH)
    return _pass(Scorer.BUDGET_HONESTY, label)


def score_case(
    case: EvaluationCase,
    payload: object | None,
    span_index: Mapping[SpanId, SourceSpan] | None = None,
) -> ScoreResult:
    """Score one case's response document with the property the case names.

    Args:
        case: Labelled case naming the scorer.
        payload: Decoded response document, or `None` when the gateway refused the response.
        span_index: Stored spans of the case's pinned pack; required by the two citation scorers.

    Returns:
        The case's one score, with a typed failure reason when the property does not hold.

    Raises:
        ValueError: If a citation case is scored without its pinned pack's spans, because a
            citation could not be resolved and the verdict would be invented.

    Notes:
        This is the whole scorer path: it reads the case and the document and nothing else. It has
        no gateway, no clock, no storage and no model, which is what makes a model-as-judge loop
        impossible rather than merely unused (ADR-013).
    """
    if case.scorer is Scorer.SCHEMA_VALIDITY:
        return score_schema_validity(case, payload)
    if case.scorer is Scorer.SCHEDULE_FEASIBILITY:
        return score_schedule_feasibility(case, payload)
    if case.scorer is Scorer.CRITERION_COVERAGE:
        return score_criterion_coverage(case, payload)
    if span_index is None:
        raise ValueError(
            f"case {case.case!r} scores a citation, so scoring needs the stored spans of the "
            "pinned pack"
        )
    if case.scorer is Scorer.REFERENCE_EXACTNESS:
        return score_reference_exactness(case, payload, span_index)
    if case.scorer is Scorer.CITATION_SUPPORT:
        return score_citation_support(case, payload, span_index)
    # The case model refuses `BUDGET_HONESTY`, so no other value can reach here.
    raise AssertionError(f"unhandled scorer {case.scorer}")


def _claim_text(citation: _Citation) -> str:
    """Return the text one citation's claim offsets address, or an empty string.

    Args:
        citation: Normalised citation whose offsets address the returned lesson body or answer.

    Returns:
        The addressed slice, or `""` when the offsets fall outside the text. A claim that
        addresses nothing supports nothing, so an out-of-range span is not text to score.
    """
    if citation.claim_start < 0 or citation.claim_end > len(citation.claim_text):
        return ""
    return citation.claim_text[citation.claim_start : citation.claim_end]


@dataclass(frozen=True, slots=True)
class _Citation:
    """One citation-shaped view of a lesson citation or a tutor claim reference.

    `Lesson` and `TutorProposal` carry two different citation types: one states its pack, snapshot
    and validation state, the other only the span and the claim. Both scorers need the same facts,
    so each response is normalised into this view once rather than read twice with two shapes.

    Attributes:
        span_id: Passage the citation names.
        snapshot_id: Snapshot the lesson citation states, or `None` for a tutor claim, which leaves
            that resolution to the runtime.
        pack_id: Pack the lesson citation states, or `None` for a tutor claim.
        pack_version: Version the lesson citation states, or `None` for a tutor claim.
        claim_start: Zero-based claim offset into the returned text.
        claim_end: Exclusive end of the claim.
        display_locator: Locator the response states, or `None`.
        claim_text: The text the offsets address: the lesson body or the tutor answer.
        validation: Validation state the lesson citation states, or `None` for a tutor claim.
    """

    span_id: SpanId
    snapshot_id: str | None
    pack_id: str | None
    pack_version: int | None
    claim_start: int
    claim_end: int
    display_locator: str | None
    claim_text: str
    validation: CitationValidationState | None


def _citations(case: EvaluationCase, payload: object | None) -> tuple[_Citation, ...] | None:
    """Normalise the citations one response carries, or refuse a document that carries none.

    Args:
        case: Case naming the task whose response is read.
        payload: Decoded response document, or `None`.

    Returns:
        One normalised citation per lesson citation or tutor claim, or `None` when the document
        does not parse as the task's contract.
    """
    if case.task is CaseTask.LESSON_MATERIALISER:
        lesson = _parse(Lesson, payload)
        if lesson is None:
            return None
        return tuple(_lesson_citation(citation, lesson) for citation in lesson.citations)
    tutor = _parse(TutorProposal, payload)
    if tutor is None:
        return None
    return tuple(
        _Citation(
            span_id=claim.span_id,
            snapshot_id=None,
            pack_id=None,
            pack_version=None,
            claim_start=claim.claim_start,
            claim_end=claim.claim_end,
            display_locator=claim.display_locator,
            claim_text=tutor.answer_text,
            validation=None,
        )
        for claim in tutor.claim_citations
    )


def _lesson_citation(citation: Citation, lesson: Lesson) -> _Citation:
    """Normalise one lesson citation, addressing its claim offsets into the lesson body.

    Args:
        citation: Citation the lesson response carries.
        lesson: Validated lesson the citation belongs to, whose body the offsets address.

    Returns:
        The normalised citation with the pack, snapshot and validation state it stated.
    """
    return _Citation(
        span_id=citation.span_id,
        snapshot_id=citation.snapshot_id,
        pack_id=citation.pack_id,
        pack_version=citation.pack_version,
        claim_start=citation.claim_start,
        claim_end=citation.claim_end,
        display_locator=citation.display_locator,
        claim_text=lesson.body,
        validation=citation.validation,
    )


def micro_usd_from_usd(amount: Decimal) -> int:
    """Convert one dollar amount to exact integer micro-USD, never a float.

    Args:
        amount: Budget in US dollars, for example `5` or `0.0125`, as an exact decimal.

    Returns:
        The amount in whole micro-USD.

    Raises:
        ValueError: If the amount is not finite, is not positive, or needs more than six decimal
            places to be exact. The conversion is deliberately uncapped: the owner's $30 ledger cap
            and the $5 optimization default are decided against the ledger by
            `admitted_budget_micro_usd`, not by a second limit hidden in a parser.
    """
    if not amount.is_finite():
        raise ValueError("a budget amount must be a finite decimal")
    if amount <= 0:
        raise ValueError("a budget amount must be positive")
    scaled = amount * MICRO_USD_PER_USD
    whole = scaled.to_integral_value()
    if whole != scaled:
        raise ValueError(
            "a budget amount needs at most six decimal places to be exact in micro-USD"
        )
    return int(whole)


def admitted_budget_micro_usd(
    *, requested_micro_usd: int, remaining_micro_usd: int | None, explicit: bool
) -> int:
    """Return the amount one optimization pass is admitted to spend.

    Args:
        requested_micro_usd: The amount the command line asked for, or the owner's default.
        remaining_micro_usd: The shared ledger's remaining balance, or `None` when the pass uses an
            in-process ledger and has no shared balance to respect.
        explicit: Whether the command line stated the amount. ADR-013's amendment lets an explicit
            amount lower the cap but not raise it above the balance, so an explicit amount above
            the balance is refused; the default is merely lowered by the balance, because the owner
            decided a default rather than a new ledger cap.

    Returns:
        The admitted amount in integer micro-USD: never more than the requested amount, and never
        more than the remaining balance when one exists. Zero is possible when the ledger is spent,
        and the first budget check then refuses the call.

    Raises:
        ValueError: If the requested amount is negative, which would describe a credit.
        BudgetRefusedFailure: With `BUDGET_EXCEEDED` when an explicit amount exceeds the remaining
            balance, before any call is made and before any report is written.
    """
    if requested_micro_usd < 0:
        raise ValueError("a requested budget is a non-negative integer micro-USD amount")
    if remaining_micro_usd is None:
        return requested_micro_usd
    if remaining_micro_usd < 0:
        # A ledger already past its cap admits nothing; the caller's guard reports the refusal with
        # the figures it holds.
        return 0
    if explicit and requested_micro_usd > remaining_micro_usd:
        raise BudgetRefusedFailure(
            limit_micro_usd=remaining_micro_usd,
            spent_micro_usd=0,
            estimate_micro_usd=requested_micro_usd,
        )
    return min(requested_micro_usd, remaining_micro_usd)


class MemorySpendLedger:
    """In-memory `SpendLedger` for an offline pass, recording the same rows as SQLite would.

    The offline path makes no provider call, so it must not touch the owner's $30 ledger: an
    `unknown` row written there would be charged a real ceiling for a response that cost nothing.
    This double keeps the same rows in process, so the guard's checks, the variant deltas and the
    budget-honesty scorer run unchanged while no file, socket or credential is involved.
    """

    def __init__(self) -> None:
        """Prepare an empty ledger."""
        self._records: list[SpendRecord] = []

    @property
    def records(self) -> tuple[SpendRecord, ...]:
        """Return the rows this double recorded, oldest first.

        Returns:
            The appended records, so a caller can inspect what the run charged.
        """
        return tuple(self._records)

    def totals(self, scope: Scope) -> SpendTotals:
        """Return the totals of the recorded rows, as the real ledger reports them.

        Args:
            scope: Owner and optional journey; the double holds one owner's rows already, so the
                scope is accepted for the seam and changes no figure.

        Returns:
            The row count, the summed integer cost and the count of `unknown` rows.
        """
        recorded = sum(record.cost_micro_usd or 0 for record in self._records)
        unknown = sum(1 for record in self._records if record.basis is SpendBasis.UNKNOWN)
        return SpendTotals(
            records=len(self._records),
            recorded_cost_micro_usd=recorded,
            unknown_calls=unknown,
        )

    def append(self, scope: Scope, record: SpendRecord) -> None:
        """Append one spend row to the in-process ledger.

        Args:
            scope: Owner and optional journey the row would be written with.
            record: Already validated spend record.

        Returns:
            None. The double holds no run table, so it accepts the record the guard validated.
        """
        self._records.append(record)


class ReplayGateway:
    """Deterministic `ModelGateway` that answers from the set's committed recorded responses.

    The offline path needs a gateway behind the same seam the live adapter implements, and the
    labelled set already holds the response each case was recorded with. This gateway resolves one
    exact `(task, request document)` pair to that response, validates it as the task's contract and
    reports unknown usage, because a recorded response never reported tokens or a cost. It opens no
    socket, reads no key, reads no clock and writes nothing, so two runs answer identically.

    Attributes:
        prompt_version: Version recorded as the provenance of the response.
    """

    def __init__(self, cases: CaseSet, *, prompt_version: str) -> None:
        """Index the set's recorded responses by task and exact request document.

        Args:
            cases: Loaded labelled set holding the cases and their recordings.
            prompt_version: Prompt version recorded on every result, for example `v1`.

        Raises:
            EvaluationSetError: If two cases share the same task and request document but were
                recorded with different responses, because no exact lookup could then decide which
                one a request means.
        """
        self._prompt_version = prompt_version
        self._answers: dict[tuple[str, str], object] = {}
        for case in cases.cases:
            key = (case.task.value, case.input)
            if key in self._answers and self._answers[key] != cases.recording(case):
                raise EvaluationSetError(
                    "two cases share one task and request document but carry different recorded "
                    "responses, so the replay cannot answer that request unambiguously"
                )
            self._answers[key] = cases.recording(case)

    def capabilities(self) -> Capabilities:
        """Report that the replay backend is a declaration rather than a measured provider.

        Returns:
            A capability record whose `probed` flag is False and whose provider name says
            `evaluation-replay`.
        """
        return Capabilities(
            provider=EVALUATION_MODEL,
            model=EVALUATION_MODEL,
            supports_streaming=False,
            supports_native_json_schema=False,
            supports_json_mode=False,
            supports_tool_calls=False,
            reports_token_usage=False,
            context_window_tokens=None,
            max_output_tokens=None,
            probed=False,
        )

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse a streamed request, because every labelled case asks for one validated answer.

        Args:
            task: Task slug the caller asked for; unused.
            context: Prompt-ready request context; unused.
            limits: Generation budget; unused.

        Raises:
            NotImplementedError: Always. The harness never streams, and replaying a recorded answer
                as a stream would claim a streamed measurement this set never made.
        """
        raise NotImplementedError("the prompt-optimisation harness scores one answer per case")

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Return the recorded response that answers this exact task and request document.

        Args:
            task: Prompt task the case exercises.
            context: Request document the harness rendered from the case.
            output_schema: Strict proposal model the recorded document must satisfy.
            limits: Generation budget; recorded by the caller, since a replay never tokenises.

        Returns:
            The validated proposal with the set's recorded provenance and honest unknown usage.

        Raises:
            EvaluationSetError: If the set recorded no response for this exact task and request.
            ModelGatewayError: `INVALID_MODEL_OUTPUT` when the recorded document does not satisfy
                the task contract, which is scored as a schema-invalid case rather than a crash.
        """
        document = self._answers.get((task, context))
        if document is None:
            raise EvaluationSetError(
                f"the labelled set recorded no response for task {task!r}, so the replay has "
                "nothing to stand in for provider output"
            )
        validated = _parse(output_schema, document)
        if validated is None:
            raise ModelGatewayError(
                ErrorCode.INVALID_MODEL_OUTPUT,
                f"the recorded response for task {task!r} did not satisfy "
                f"{output_schema.__name__} at prompt version {self._prompt_version!r}",
                details={
                    "task": task,
                    "prompt_version": self._prompt_version,
                    "output_schema": output_schema.__name__,
                    "attempts": 1,
                    "failure_kind": "schema",
                },
            )
        return ModelResult(
            output=validated,
            prompt_version=self._prompt_version,
            model_version=EVALUATION_MODEL,
            usage=Usage(unknown=True),
            repairs=0,
        )


#: A factory returning one gateway for one variant; the CLI wires the scripted or live backend.
#:
#: It receives the pass's guard as well as the variant because a live adapter probes the provider
#: once per gateway, and that probe is real spend the factory records through the guard. A gateway
#: returned here must not record the usage of the results `generate` returns: the harness records
#: every scored completion exactly once, so a listener of its own would charge one call twice. The
#: factory owns the gateway's lifecycle, including closing it.
type GatewayFactory = Callable[[PromptVariant, LiveBudgetGuard], ModelGateway]


@dataclass(frozen=True, slots=True)
class OptimizationRequest:
    """Everything one optimisation pass needs: the set, the variants, the decision and the cap.

    Attributes:
        cases: The loaded labelled set.
        baseline: The variant the run compares against.
        candidates: The variants the run evaluates, at least one, each version once.
        decision: The promotion decision the run records.
        cap_micro_usd: Cumulative spend ceiling of this pass, in integer micro-USD, including spend
            already on the ledger.
        run_id: Operation run the pass's spend rows name.
        reserve_calls: Calls the pass makes outside its scored cases, one capability probe per
            variant on a live run, so the reserved envelope covers them too. Zero for a replay.
    """

    cases: CaseSet
    baseline: PromptVariant
    candidates: tuple[PromptVariant, ...]
    decision: PromotionDecision
    cap_micro_usd: int
    run_id: RunId = EVALUATION_RUN_ID
    reserve_calls: int = 0

    def __post_init__(self) -> None:
        """Reject a request no report could describe.

        Raises:
            ValueError: If there is no candidate, the cap is negative, two variants share a version,
                or the decision promotes the baseline or a variant the request does not evaluate.
                The report contract checks some of this later; refusing here yields the sentence a
                developer can act on.
        """
        if not self.candidates:
            raise ValueError("an optimisation pass evaluates at least one candidate variant")
        if self.cap_micro_usd < 0:
            raise ValueError("a spend ceiling is a non-negative integer micro-USD amount")
        if self.reserve_calls < 0:
            raise ValueError("reserve_calls is a non-negative count of uncovered calls")
        versions = [self.baseline.version, *(variant.version for variant in self.candidates)]
        if len(set(versions)) != len(versions):
            raise ValueError(
                "a prompt-optimisation report evaluates each prompt version once, so a pass names "
                "one variant per version"
            )
        promoted = self.decision.promoted
        if promoted is None:
            return
        if promoted.version == self.baseline.version:
            raise ValueError(
                "the baseline is the prompt that is already published, so promoting it records no "
                "change; a promotion names a candidate or records that nothing was promoted"
            )
        if promoted.version not in {variant.version for variant in self.candidates}:
            raise ValueError(
                f"the decision promotes {promoted.version}, which this pass does not evaluate; a "
                "promotion must be one of the candidate variants"
            )


@dataclass(frozen=True, slots=True)
class VariantOutcome:
    """One variant's contract result plus the per-case scores it was built from.

    Attributes:
        variant: The variant that was scored.
        result: The contract result: case count, pass count and ledger spend.
        scores: One score per case, in set order, plus the variant's budget-honesty score last.
    """

    variant: PromptVariant
    result: PromptVariantResult
    scores: tuple[ScoreResult, ...]


@dataclass(frozen=True, slots=True)
class OptimizationRun:
    """One optimisation pass: the contract report and the detailed scores behind it.

    Attributes:
        report: The validated `PromptOptimizationReport` the CLI writes.
        outcomes: One outcome per variant, baseline first, in the order the run scored them.
        case_counts: Number of labelled cases per task, so a summary can state what the counts mean.
    """

    report: PromptOptimizationReport
    outcomes: tuple[VariantOutcome, ...]
    case_counts: Mapping[str, int]


def run_optimization(
    request: OptimizationRequest,
    *,
    gateway_for: GatewayFactory,
    ledger: SpendLedger,
    scope: Scope,
    model: str,
    opening: OpeningBalance = OFFLINE_OPENING_BALANCE,
    clock: Callable[[], datetime] = utc_now,
    prepare_run: Callable[[], None] | None = None,
) -> OptimizationRun:
    """Run every variant over the labelled set under the ledger and return the report.

    Args:
        request: The set, variants, promotion decision and spend ceiling.
        gateway_for: Factory returning the gateway one variant's cases are sent through. It must
            report usage on the returned result and record none itself, because this function
            records every completion exactly once.
        ledger: Spend storage the guard reads before each call and writes after it.
        scope: Authenticated owner the pass is scoped to.
        model: Provider model identifier the spend rows record.
        opening: Spend that predates the ledger; zero for the offline double, the measured LIVE.01
            balance for the live path.
        clock: Instant source for spend rows, injectable so a test needs no wall clock.
        prepare_run: Optional hook run once after the reservation succeeds, for the live path's
            ledger run row; a refused pass therefore writes nothing (LIVE.02's rule).

    Returns:
        The contract report and the per-case scores it counts.

    Raises:
        ValueError: If the model identifier is blank, which would make no spend row attributable.
        BudgetRefusedFailure: With `BUDGET_EXCEEDED` when the pass's envelope does not fit the
            ceiling, before any call is made.
        OptimizationSpendMismatch: If a variant's reported spend is not the ledger delta, which
            means the harness and the ledger disagree about money.
    """
    if not model.strip():
        raise ValueError("model must be a non-empty provider model identifier")
    variants = (request.baseline, *request.candidates)
    ceiling = CallCeiling(
        context_tokens=EVALUATION_LIMITS.max_context_tokens,
        output_tokens=EVALUATION_LIMITS.max_output_tokens,
        calls=len(request.cases.cases) * len(variants) + request.reserve_calls,
    )
    guard = _guarded(
        request,
        ledger=ledger,
        scope=scope,
        model=model,
        ceiling=ceiling,
        opening=opening,
        clock=clock,
    )
    guard.reserve(request.run_id)
    try:
        if prepare_run is not None:
            prepare_run()
        outcomes = tuple(
            _score_variant(guard, request, variant, gateway_for) for variant in variants
        )
    finally:
        # A refusal mid-pass still closes the reservation, so the ledger account stays readable.
        guard.finish()
    budget = guard.account().require_budget()
    report = PromptOptimizationReport(
        baseline=outcomes[0].result,
        candidates=tuple(outcome.result for outcome in outcomes[1:]),
        promoted=request.decision.promoted,
        decision=request.decision.decision,
        budget=BudgetState(
            cap_micro_usd=request.cap_micro_usd,
            spent_micro_usd=budget.spent_micro_usd,
            remaining_micro_usd=budget.remaining_micro_usd,
        ),
    )
    return OptimizationRun(
        report=report,
        outcomes=outcomes,
        case_counts=_case_counts(request.cases.cases),
    )


def _guarded(
    request: OptimizationRequest,
    *,
    ledger: SpendLedger,
    scope: Scope,
    model: str,
    ceiling: CallCeiling,
    opening: OpeningBalance,
    clock: Callable[[], datetime],
) -> LiveBudgetGuard:
    """Build the budget guard one pass is bracketed by, refusing a cap below the opening balance.

    Args:
        request: The pass, for its spend ceiling.
        ledger: Spend storage the guard reads and writes.
        scope: Authenticated owner the pass is scoped to.
        model: Provider model identifier the spend rows record.
        ceiling: Conservative envelope of the whole pass.
        opening: Spend that predates the ledger.
        clock: Instant source for spend rows.

    Returns:
        The guard, before its reservation.

    Raises:
        BudgetRefusedFailure: With `BUDGET_EXCEEDED` when the opening charge alone exceeds the
            ceiling, so no pass against this ledger could ever be decided.
    """
    try:
        return LiveBudgetGuard(
            ledger=ledger,
            scope=scope,
            model=model,
            cap_micro_usd=request.cap_micro_usd,
            ceiling=ceiling,
            opening=opening,
            clock=clock,
        )
    except ValueError as error:
        # Validated inputs leave one constructor refusal: the opening balance exceeds the cap. That
        # is a budget refusal, not a defect, and it must carry the closed BUDGET_EXCEEDED code.
        raise BudgetRefusedFailure(
            limit_micro_usd=request.cap_micro_usd,
            spent_micro_usd=opening.total_charge_micro_usd,
            estimate_micro_usd=ceiling.estimate_micro_usd,
        ) from error


def _score_variant(
    guard: LiveBudgetGuard,
    request: OptimizationRequest,
    variant: PromptVariant,
    gateway_for: GatewayFactory,
) -> VariantOutcome:
    """Score one variant's cases through one gateway and read its spend from the ledger.

    Args:
        guard: The pass's reserved guard.
        request: The pass, for its case set.
        variant: The variant under evaluation.
        gateway_for: Factory returning the gateway this variant's cases are sent through.

    Returns:
        The variant's contract result and every score behind it.

    Notes:
        The factory runs inside this variant's ledger span, so a live adapter's one-time capability
        probe is charged to the variant that needed it rather than to an unaccounted gap between
        variants. The probe's calls are covered by the pass's reserved envelope.

    Raises:
        BudgetRefusedFailure: With `BUDGET_EXCEEDED` when the ledger cannot cover the next call.
        OptimizationSpendMismatch: If the reported spend is not the ledger's delta.
    """
    gateway = gateway_for(variant, guard)
    before = guard.account().spent_micro_usd
    scores = tuple(_score_one(guard, gateway, request.cases, case) for case in request.cases.cases)
    after = guard.account().spent_micro_usd
    # The report's spend is the ledger's own delta across this variant. It is read, never computed
    # from tokens or from the per-call estimate, and a scripted response's unknown row costs the
    # conservative ceiling the ledger charges rather than an invented figure.
    spend = after - before
    honesty = score_budget_honesty(
        label=variant.label,
        recorded_micro_usd=spend,
        ledger_before_micro_usd=before,
        ledger_after_micro_usd=after,
    )
    if not honesty.passed:
        raise OptimizationSpendMismatch(
            f"{SPEND_MISMATCH_MESSAGE}; variant={variant.label} recorded={spend} "
            f"before={before} after={after}"
        )
    passed = sum(1 for score in scores if score.passed)
    result = PromptVariantResult(
        variant=variant, cases=len(scores), passed=passed, spend_micro_usd=spend
    )
    _LOGGER.info(
        "prompt_optimization.variant label=%s version=%s cases=%d passed=%d spend_micro_usd=%d",
        variant.label,
        variant.version,
        result.cases,
        result.passed,
        result.spend_micro_usd,
    )
    return VariantOutcome(variant=variant, result=result, scores=(*scores, honesty))


def _score_one(
    guard: LiveBudgetGuard,
    gateway: ModelGateway,
    cases: CaseSet,
    case: EvaluationCase,
) -> ScoreResult:
    """Send one case through the gateway, record its spend and score its response.

    Args:
        guard: The pass's reserved guard, which checks the ledger before the call.
        gateway: The variant's gateway.
        cases: The loaded set, for the case's pinned spans.
        case: The case to score.

    Returns:
        The case's score. A response the gateway refused is scored as a schema-invalid case, and
        the possibly billed call is recorded as unknown so the ledger charges its ceiling. A
        provider failure before any document is a failing case with `PROVIDER_FAILURE` instead: it
        is logged with structure only and the pass continues, because one bad response must not
        abort a comparison the ledger already paid for.

    Raises:
        BudgetRefusedFailure: With `BUDGET_EXCEEDED` when the ledger cannot cover this call, which
            stops the pass rather than scoring around an exhausted balance.
    """
    # The ledger is read immediately before every call, so a retry or a preceding expensive case
    # decides this one on the balance the ledger holds now rather than on an opening read.
    guard.before_call()
    try:
        result = gateway.generate(
            case.task.value,
            case.input,
            output_contract(case.task),
            EVALUATION_LIMITS,
        )
    except ModelGatewayError:
        # The response was refused as model output; the completion may already have been billed, so
        # the row stays unknown and the ledger charges its conservative ceiling (T30).
        guard.record_unknown()
        score = _fail(case.scorer, case.case, ScoreReason.SCHEMA_INVALID)
    except ProviderFailure as error:
        # A provider that never produced a document is a failed case, not a failed pass. The call
        # may already have been billed, so its row is unknown and the remaining cases still score.
        # The diagnostic names only the closed kind, status and a text-free body shape.
        guard.record_unknown()
        _log_provider_failure(case, error)
        score = _fail(case.scorer, case.case, ScoreReason.PROVIDER_FAILURE)
    else:
        usage = result.usage
        # One completion, one row: the figures the adapter reported, with no cached count invented.
        guard.record_usage(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            reported_cost=usage.cost,
        )
        spans: Mapping[SpanId, SourceSpan] = cases.spans_for(case) if case.pack is not None else {}
        score = score_case(case, _document(result.output), span_index=spans)
    _LOGGER.info(
        "prompt_optimization.case case=%s task=%s scorer=%s passed=%s reason=%s",
        case.case,
        case.task.value,
        score.scorer.value,
        score.passed,
        score.reason.value,
    )
    return score


def _log_provider_failure(case: EvaluationCase, error: ProviderFailure) -> None:
    """Record one case's provider failure with closed codes and structure only.

    Args:
        case: Case whose generation the gateway failed.
        error: Typed provider failure the gateway raised.

    Returns:
        None. A live failure adds the adapter's kind, status and text-free body shape; any other
        provider failure logs only its closed code, so a message, a prompt or model text can never
        reach a log line through this path.
    """
    if isinstance(error, LiveProviderError):
        shape = error.malformed_shape
        if shape is None:
            _LOGGER.warning(
                "prompt_optimization.provider_failure case=%s code=%s kind=%s status=%s",
                case.case,
                error.code.value,
                error.kind.value,
                error.status,
            )
            return
        # The shape names envelope keys, Python type names and counts. It carries no content, no
        # excerpt and no header, which is what lets this line stay useful and still be safe to keep.
        _LOGGER.warning(
            "prompt_optimization.provider_failure case=%s code=%s kind=%s status=%s "
            "body_bytes=%s body_json=%s top_level_keys=%s top_level_key_count=%s choices=%s "
            "choice_keys=%s choice_key_count=%s message_keys=%s message_key_count=%s "
            "content_type=%s content_types=%s content_length=%s content_parts=%s "
            "content_item_keys=%s content_item_key_count=%s finish_reason=%s",
            case.case,
            error.code.value,
            error.kind.value,
            error.status,
            shape.body_bytes,
            shape.body_is_json,
            shape.top_level_keys,
            shape.top_level_key_count,
            shape.choices_length,
            shape.choice_keys,
            shape.choice_key_count,
            shape.message_keys,
            shape.message_key_count,
            shape.content_python_type,
            shape.content_types,
            shape.content_length,
            shape.content_part_count,
            shape.content_item_keys,
            shape.content_item_key_count,
            shape.finish_reason,
        )
        return
    _LOGGER.warning(
        "prompt_optimization.provider_failure case=%s code=%s", case.case, error.code.value
    )


def _document(output: StrictModel) -> object:
    """Return one validated proposal as the JSON document the scorers read.

    Args:
        output: The validated proposal a gateway returned.

    Returns:
        The proposal's JSON-shaped mapping. Scoring a validated model would trust the gateway's
        parse; scoring the document keeps the contract check in the scorer where it belongs.
    """
    return output.model_dump(mode="json")


def _case_counts(cases: Sequence[EvaluationCase]) -> Mapping[str, int]:
    """Count the labelled cases per task.

    Args:
        cases: Cases of the loaded set.

    Returns:
        Case count per task value, including only the tasks the set exercises, so a printed summary
        states what one variant's total covers.
    """
    counts: dict[str, int] = {}
    for case in cases:
        counts[case.task.value] = counts.get(case.task.value, 0) + 1
    return counts


class OptimizationSpendMismatch(RuntimeError):
    """A variant's reported spend is not the ledger delta, so the report would misstate money.

    It cannot happen by construction on the paths this module ships: the variant's figure is the
    delta, and the scorer is the assertion that it still is. It exists so a future edit that swaps
    the figure for an estimate fails loudly instead of publishing a cost nobody recorded.
    """


__all__ = [
    "CaseSet",
    "CaseTask",
    "DEFAULT_EVALUATIONS_ROOT",
    "EVALUATION_LIMITS",
    "EVALUATION_OWNER",
    "EVALUATION_RUN_ID",
    "EvaluationCase",
    "EvaluationSetError",
    "MemorySpendLedger",
    "OFFLINE_OPENING_BALANCE",
    "OptimizationRequest",
    "OptimizationRun",
    "OptimizationSpendMismatch",
    "OPTIMIZATION_BUDGET_DEFAULT_MICRO_USD",
    "OPTIMIZATION_BUDGET_DEFAULT_USD",
    "PromotionDecision",
    "ReplayGateway",
    "ScheduleExpectation",
    "ScoreReason",
    "ScoreResult",
    "Scorer",
    "VariantOutcome",
    "admitted_budget_micro_usd",
    "load_case_set",
    "micro_usd_from_usd",
    "output_contract",
    "run_optimization",
    "score_budget_honesty",
    "score_case",
    "score_citation_support",
    "score_criterion_coverage",
    "score_reference_exactness",
    "score_schedule_feasibility",
    "score_schema_validity",
]
