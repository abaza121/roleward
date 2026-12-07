"""The inference benchmark entry point: one reproducible command, rows that can never claim a win.

Plan §4 ("Experiment and promotion protocol") asks every inference comparison to publish the same
figures from one reproducible command before any promotion decision, and CP-INFER-1 and CP-INFER-2
need that command to be offline, deterministic and impossible to mistake for a live measurement.
This module is it. `python -m roleward.dev benchmark-inference --scenario analysis --mode scripted`
loads the reviewed cases under `evaluations/inference/`, executes one arm over them and emits the
report contract's rows through `roleward.dev.inference_report`. The rows are the deliverable and
`report_document` is the run's only document shape; `comparison_document` scores two arms' rows
through `roleward.dev.inference_report.assess_promotion` and adds no CLI flag, no variant and no
winner.

What one run executes
---------------------
The labelled cases are the benchmark's inputs, and their reviewed expectation entries are the
recorded answers a scripted replay returns. `ReplayGateway` answers each case with that recorded
document through the same seam the live adapter implements, and the recorded text is validated by
`roleward.adapters.llm.live.validate_completion_text` — the adapter's own JSON and strict-schema
path, not a second copy of it. The runner then proves the validated label against the frozen
inputs the case pins: every quoted span must be the exact slice of the frozen file at the stated
half-open code-point offsets, every requirement label must be a canonical identifier, and every
closed vocabulary value must be one the contracts already publish. A case that fails any step stays
a failed row with its closed reason and its failure counted; it is never dropped, because a report
that removed a failure could read as faster or more complete than the run that produced it.

Arms, transports and the unavailable split
------------------------------------------
`baseline` replays the recorded answer through the buffered path with the production generation
ceiling. `streaming` replays the same validated answer in fixed-width scripted deltas so the
diagnostic transport's row shape and first-delta field are exercised offline; INF-C03 owns the live
streaming measurement, and no figure here is a provider time to first token. `two_way` needs the
split strategy INF-D04 lands, so at this base every case records a `variant_unavailable` row with
`capability_unsupported` rather than pretending the arm ran. `--transport diagnostic` selects the
diagnostic row shape for a single-task arm.

Honest labelling and redaction
------------------------------
No `--mode` means `scripted`: every row is `scripted=True`, `live_disposition="unmeasured"` with a
closed reason, and its spend is a measured zero because a replay spends nothing. `summarise` keeps
the 20-sample p95 gate, so a scripted run reports `sample_too_small` rather than a tail claim, and
the document carries no winner, score or promotable field at all. A row holds identifiers, closed
labels, counts, timings and usage only; there is no slot for a prompt, a response, an excerpt, a
URL, learner data or provider reasoning, and the command prints counts and the report path rather
than a row body.

Live mode is opt-in, bounded and refused at this base
---------------------------------------------------
`--mode live` is refused — with a redacted message, before any gateway is constructed — unless
`--i-approve-live-spend` is given together with a positive `--max-calls`, a positive
`--max-spend-micros` and a reasoning profile the provider documents and verifies. A run stops when
its call, spend or elapsed ceiling is reached and records the remaining cases as `budget_exhausted`
instead of overspending. An approved live run is itself refused at this base: the benchmark replays
a reviewed label document and owns no provider-bound task asset a live model could answer, so
wiring one is a later card's decision. The refusal happens before a gateway exists, which is why
this command can make no live call at all.

Reasoning policy is a gate, a fact and an accounting rule
--------------------------------------------------------
`--reasoning-effort` selects the policy a run compares. `default` asks for the provider's own
policy and omits the reasoning member from every request; `low` adds the member plan §4 compares,
and only from a profile `roleward.adapters.llm.inference_diagnostics` publishes as documented and
verified, so an unsupported setting fails before a call rather than measuring a different policy
under a `low` label. Every row states the policy, the profile's support fact, how that support is
known and whether usage was reported, in its one closed note; the fact describes the published
profile, never a measurement this run did not make.

A live run's every admitted call is reserved before it is dispatched and settled after it, through
an injected `BudgetReservation` port: this module holds no ledger and writes no spend record. The
default live port refuses every stage, so an approved run whose caller injected none makes no call
and records `budget_exhausted` instead. A call whose usage the provider did not report — a timeout,
a refused repair, an unreported cost — settles as unknown and charges the conservative per-call
ceiling, never zero, so a run of failures still moves the spend cap towards its limit.

Scoring a comparison is a library surface, not a run
----------------------------------------------------
`comparison_document` renders the closed document the E lane publishes for a comparison: both arms'
disclosed facts, the raw paired samples and their median, the required sample floor, the optional
cost cap and the closed reasons the comparison cannot be promoted. Nothing in a run reaches it. One
CLI invocation still produces one arm, so a caller that holds both runs' rows assembles the
assessment; that is what keeps `--variant` and `--transport` meaning exactly what they already mean
and what keeps a scripted replay ineligible. The scoring itself lives in
`roleward.dev.inference_report`, so C07 and E06 publish their receipt under the same rules.

Nothing is written unless asked
-------------------------------
Without `--report` the command writes nothing and prints one summary line. With `--report PATH` it
writes the canonical document atomically — a temporary file in the same directory renamed over the
destination — and refuses a path inside `.git`, a test fixture, or an existing directory.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from functools import cache
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Literal, Protocol, TypeGuard, cast

from pydantic import model_validator

from roleward.adapters.llm.capabilities import SCRIPTED_CAPABILITIES
from roleward.adapters.llm.inference_diagnostics import (
    DOCUMENTED_REASONING_MODEL,
    NANOSECONDS_PER_MILLISECOND,
    ReasoningEffort,
    ReasoningProfile,
    published_reasoning_profile,
)
from roleward.adapters.llm.live import LiveFailureKind, LiveProviderError, validate_completion_text
from roleward.dev.fixtures import DEFAULT_EVALUATIONS_ROOT
from roleward.dev.inference_report import (
    COMPLETE,
    MEASURED,
    UNMEASURED,
    Clock,
    CountRecord,
    JsonObject,
    PhaseTimer,
    PromotionAssessment,
    ReportRow,
    TimingRecord,
    UsageRecord,
    report_document,
    summarise,
)
from roleward.engine.contracts.assessment import ProjectionState
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.gap_analysis import GapBasis
from roleward.engine.contracts.ids import CANONICAL_SLUG_PATTERN
from roleward.engine.contracts.planning import PlanSection
from roleward.engine.contracts.requirements import GapClassification
from roleward.engine.ports.model_gateway import (
    MAX_EXTRACTION_CONTEXT_TOKENS,
    MAX_EXTRACTION_OUTPUT_TOKENS,
    Capabilities,
    FailureKind,
    GenerationLimits,
    ModelGateway,
    ModelGatewayError,
    ModelResult,
    TutorStream,
)
from roleward.engine.runtime.errors import BudgetFailure, ProviderFailure
from roleward.engine.runtime.live_budget import CallCeiling

if TYPE_CHECKING:
    # The composition imports this module's document function, so its label model is a
    # type-checking reference here and the one runtime import stays inside that function.
    from roleward.dev.inference_learning import LearningComparison

#: Directory under the evaluations root that holds the inference cases and their gold labels.
INFERENCE_DIRECTORY: Final[str] = "inference"

#: The one case registry name per scenario; a scenario never reads the other's cases.
MANIFEST_FILENAMES: Final[Mapping[str, str]] = MappingProxyType(
    {"analysis": "analysis-manifest.json", "learning": "learning-manifest.json"}
)

#: The one expectation document name each registry names.
EXPECTATIONS_FILENAMES: Final[Mapping[str, str]] = MappingProxyType(
    {"analysis": "analysis-expectations.json", "learning": "learning-expectations.json"}
)

#: Document markers each registry declares, so a renamed or swapped file is refused.
MANIFEST_MARKERS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "analysis": "roleward.inference-analysis-manifest",
        "learning": "roleward.inference-learning-manifest",
    }
)

#: Document markers of the two expectation documents.
EXPECTATIONS_MARKERS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "analysis": "roleward.inference-analysis-expectations",
        "learning": "roleward.inference-learning-expectations",
    }
)

#: List member each expectation document records its entries under.
EXPECTATIONS_ENTRY_KEYS: Final[Mapping[str, str]] = MappingProxyType(
    {"analysis": "expectations", "learning": "cases"}
)

#: The only registry schema version this command understands.
SCHEMA_VERSION: Final[int] = 1

#: Task slug the replay gateway answers; it names a benchmark request, never a prompt asset.
REPLAY_TASK: Final[str] = "inference-benchmark"

#: Prompt and model versions recorded on a replayed result. Neither is a provider provenance.
REPLAY_PROMPT_VERSION: Final[str] = "v1"
REPLAY_MODEL: Final[str] = "scripted-benchmark-replay"

#: Generation ceiling every arm asks for, taken from the port's documented extraction ceiling.
GENERATION_LIMITS: Final[GenerationLimits] = GenerationLimits(
    max_output_tokens=MAX_EXTRACTION_OUTPUT_TOKENS,
    max_context_tokens=MAX_EXTRACTION_CONTEXT_TOKENS,
    max_repairs=0,
)

#: Conservative integer micro-USD one admitted call charges when the provider reported no usage.
#:
#: A call whose usage is unknown is not free (T30). It is priced at the whole context and completion
#: ceiling at the published rates, so a run of unreported calls still reaches its spend cap. The
#: figure is the same arithmetic `engine.runtime.live_budget` reserves with, and rounding up never
#: understates a spend.
CONSERVATIVE_CALL_MICROS: Final[int] = CallCeiling.for_limits(GENERATION_LIMITS).per_call_micro_usd

#: Width of one scripted delta, matching the scripted gateway's replay width.
DELTA_CHARS: Final[int] = 60

#: Closed value the report row's note carries when an arm cannot run at this base.
VARIANT_UNAVAILABLE: Final[str] = "variant_unavailable"

#: Closed label a note carries when a live run stopped at its declared ceiling.
BUDGET_EXHAUSTED: Final[str] = "budget_exhausted"

#: The closed kinds `validate_completion_text` returns, kept for a runtime membership test.
FAILURE_KINDS: Final[tuple[str, ...]] = ("json_syntax", "schema", "business_rule")

#: Closed row reasons one provider failure contributes, beside the adapter's validation kinds.
TIMEOUT_REASON: Final[str] = "timeout"
RATE_LIMITED_REASON: Final[str] = "rate_limited"
PROVIDER_UNAVAILABLE_REASON: Final[str] = "provider_unavailable"

#: Every closed reason a row's `failed:` note may carry, for a runtime membership test.
PROVIDER_FAILURE_REASONS: Final[tuple[str, ...]] = (
    TIMEOUT_REASON,
    RATE_LIMITED_REASON,
    PROVIDER_UNAVAILABLE_REASON,
)

#: Label checks the runner performs after validation, each a closed reason a row can carry.
LABEL_FAILURES: Final[tuple[str, ...]] = ("citation", "coverage", "skill", "span")

#: Case kinds the analysis registry declares.
ANALYSIS_CASE_KINDS: Final[frozenset[str]] = frozenset({"job", "review"})

#: The three prohibitions an analysis label may record, matching the card's wording.
ANALYSIS_PROHIBITION_KINDS: Final[frozenset[str]] = frozenset(
    {"invented_skill", "out_of_scope_reference", "wrong_version_citation"}
)

#: The four learning-generation stages the learning registry declares.
LEARNING_STAGES: Final[frozenset[str]] = frozenset(
    {"catalog_research", "curriculum", "lesson", "source_pack"}
)

#: The closed learning-stage outcomes. `blocked` is admitted vocabulary no frozen case uses.
LEARNING_OUTCOMES: Final[frozenset[str]] = frozenset(
    {"blocked", "complete", "limited", "ready", "reused"}
)

#: The evidence categories a gap label may assert, taken from the contracts rather than restated.
EVIDENCE_CATEGORIES: Final[frozenset[str]] = frozenset(
    {
        GapBasis.DOCUMENTED.value,
        GapBasis.INFERRED_TRANSFER.value,
        GapBasis.SELF_REPORTED.value,
        ProjectionState.DEMONSTRATED.value,
    }
)

#: A canonical `skill:` identifier, reusing the contract's own slug grammar.
SKILL_PATTERN: Final[str] = rf"skill:{CANONICAL_SLUG_PATTERN}"

#: A canonical application identifier, for example `objective:request-idempotency`.
IDENTIFIER_PATTERN: Final[str] = rf"[a-z]+:{CANONICAL_SLUG_PATTERN}"

#: Compiled form of :data:`SKILL_PATTERN`.
_SKILL: Final[re.Pattern[str]] = re.compile(SKILL_PATTERN)

#: Compiled form of :data:`IDENTIFIER_PATTERN`.
_IDENTIFIER: Final[re.Pattern[str]] = re.compile(IDENTIFIER_PATTERN)

#: Longest limitation or unmeasured statement a learning label may carry.
STATEMENT_MAX_LENGTH: Final[int] = 280

#: Directory names a report may never be written inside.
FORBIDDEN_REPORT_DIRECTORIES: Final[frozenset[str]] = frozenset({".git", "fixtures", "tests"})

#: Exit code of a run that produced its rows, and of one that could not resolve its inputs.
EXIT_OK: Final[int] = 0
EXIT_REFUSED: Final[int] = 1

#: Evaluations root this command reads unless a caller passes one, matching every fixture reader.
DEFAULT_EVALUATIONS_ROOT_PATH: Final[Path] = DEFAULT_EVALUATIONS_ROOT

#: Case registry root under the evaluations root.
DEFAULT_CASES_ROOT: Final[Path] = DEFAULT_EVALUATIONS_ROOT_PATH / INFERENCE_DIRECTORY


class BenchmarkRefusal(RuntimeError):
    """Raised when the command must stop before running, with a redacted reason.

    Attributes:
        message: One sentence naming the missing option or unresolvable input. It never carries a
            prompt, a recorded answer, a credential or a provider URL.
    """

    def __init__(self, message: str) -> None:
        """Record the redacted reason the command refused.

        Args:
            message: One sentence naming what the command needs or could not read. Safe to print.
        """
        super().__init__(message)
        self.message = message


class Scenario(StrEnum):
    """The labelled case family one run executes.

    Attributes:
        ANALYSIS: The analysis registry's job and candidate-review cases.
        LEARNING: The learning-generation registry's stage cases.
    """

    ANALYSIS = "analysis"
    LEARNING = "learning"


class Mode(StrEnum):
    """Whether a run replays reviewed material or measures a provider.

    Attributes:
        SCRIPTED: Replay the recorded answers offline; every row is unmeasured.
        LIVE: Measure a provider under an operator's explicit approval and declared bounds.
    """

    SCRIPTED = "scripted"
    LIVE = "live"


class Variant(StrEnum):
    """The arm a run executes.

    Attributes:
        BASELINE: The current buffered default: one validated answer per case.
        STREAMING: One answer per case on the diagnostic transport, retaining a separate baseline.
        TWO_WAY: The serial versus two-task split comparison, which needs INF-D04's strategy.
    """

    BASELINE = "baseline"
    STREAMING = "streaming"
    TWO_WAY = "two_way"


class Transport(StrEnum):
    """The transport a single-task arm replays or measures over.

    Attributes:
        BUFFERED: One buffered answer; no time to first delta can be shown.
        DIAGNOSTIC: One answer read as deltas, so a first-delta figure exists.
    """

    BUFFERED = "buffered"
    DIAGNOSTIC = "diagnostic"


class BudgetReservation(Protocol):
    """The one admission surface a live run needs, injected by whoever owns the ledger.

    Plan §7.2 makes the spend ledger the hard cap and plan §7.3 puts the check before the call and
    the record after it. This command owns neither: it asks the injected port whether one stage may
    proceed, and tells it afterwards whether the call's usage was known, so a caller can settle a
    reservation as unknown rather than as a free call. A port that refuses every stage is the
    default for `--mode live`, which is what keeps an approved run unaccounted for by nobody from
    making a call.
    """

    def reserve(self, stage: str) -> bool:
        """Ask whether one case may dispatch a call under the current budget.

        Args:
            stage: The case identifier the call belongs to, a closed registry label.

        Returns:
            True only when the ledger can cover the call's conservative worst case.
        """
        ...

    def settle(self, stage: str, *, usage_known: bool) -> None:
        """Report to the port what one admitted call actually reported.

        Args:
            stage: The case identifier the settled call belonged to.
            usage_known: Whether the provider reported complete usage figures. False means the
                reservation must be settled as unknown, never released as a free call.
        """
        ...


class RefusingBudgetReservation:
    """Default live admission: refuse every stage, so no unaccounted call is ever dispatched.

    An approved live run is refused at this base, so there is no ledger to inject. This port keeps
    the run conservative instead of optimistic: every case is recorded `budget_exhausted` and the
    gateway is never called, which is the same outcome the command's own refusal produces.
    """

    def reserve(self, stage: str) -> bool:
        """Refuse one stage because no ledger is available to reserve against.

        Args:
            stage: Case identifier the call would have belonged to.

        Returns:
            False, always.
        """
        del stage
        return False

    def settle(self, stage: str, *, usage_known: bool) -> None:
        """Accept a settlement that can never follow, because nothing was reserved.

        Args:
            stage: Case identifier the unused reservation would have named.
            usage_known: Ignored; no call was admitted.
        """
        del stage, usage_known


@dataclass(frozen=True, slots=True)
class BenchmarkRequest:
    """One requested benchmark run, before any case is read.

    Attributes:
        scenario: Case family to execute.
        mode: `scripted` replay or an approved live measurement.
        variant: Arm to execute.
        transport: Transport the single-task arm uses.
        report_path: File to write the canonical document to, or `None` to write nothing.
        max_calls: Gateway-call ceiling of a live run, or `None` for an offline run.
        max_spend_micros: Spend ceiling of a live run in integer micro-USD, or `None`.
        live_approved: True only when the operator passed the explicit live approval flag.
        reasoning_effort: Policy the run compares. `default` omits the provider's reasoning member;
            `low` adds it and needs a profile that documents and verifies support.
        budget: Reservation port a live run asks before each call and settles after it, or `None`
            for an offline run or for the default refusing port. A scripted run never consults it.
        max_elapsed_ms: Wall-clock milliseconds a live run may take, or `None` for no time bound.
    """

    scenario: Scenario
    mode: Mode
    variant: Variant
    transport: Transport
    report_path: Path | None
    max_calls: int | None
    max_spend_micros: int | None
    live_approved: bool
    reasoning_effort: ReasoningEffort = "default"
    budget: BudgetReservation | None = None
    max_elapsed_ms: int | None = None


@dataclass(frozen=True, slots=True)
class BenchmarkRun:
    """The outcome of one run: the canonical document, its rows and the process exit code.

    Attributes:
        document: The canonical report document `report_document` built from `rows`.
        rows: Every produced row, failures included.
        exit_code: `EXIT_OK` for a completed run. A row whose validation failed is the run's
            result, not a command failure, so it never changes the exit code.
        admitted_calls: Gateway calls the run admitted, counting a repair as the second call it is.
        spent_micros: Integer micro-USD the run charged against its spend ceiling, with an unknown
            usage priced at :data:`CONSERVATIVE_CALL_MICROS` rather than at zero.
    """

    document: Mapping[str, object]
    rows: tuple[ReportRow, ...]
    exit_code: int
    admitted_calls: int = 0
    spent_micros: int = 0


@dataclass(frozen=True, slots=True)
class _CaseOutcome:
    """What one case produced and what it cost the run's declared ceilings.

    Attributes:
        row: The row the case reported, failures included.
        admitted_calls: Gateway calls the attempt admitted; a repair is a second call.
        spent_micros: Integer micro-USD the attempt charges, conservatively when usage is unknown.
        usage_known: Whether the provider reported complete usage, which is what the reservation
            port settles with. False is settled as unknown, never as a zero-cost call.
    """

    row: ReportRow
    admitted_calls: int
    spent_micros: int
    usage_known: bool


@dataclass(frozen=True, slots=True)
class BenchmarkCase:
    """One labelled case and the recorded answer a scripted replay returns for it.

    Attributes:
        case_id: Case label from the registry, for example `analysis-001`.
        case_version: Version of the case's frozen input and expectations.
        scenario: Case family the case belongs to.
        expectation: The case's reviewed expectation entry, replayed as the recorded answer.
    """

    case_id: str
    case_version: int
    scenario: Scenario
    expectation: Mapping[str, object]


class ReplaySpan(StrictModel):
    """One exact frozen passage a label quotes, at half-open code-point offsets.

    Attributes:
        file: Path of the frozen input relative to the evaluations root.
        start: Zero-based code-point offset of the first quoted character.
        end: Exclusive end offset of the quoted range.
        text: Exactly `file[start:end]`, as the label recorded it.
    """

    file: str
    start: int
    end: int
    text: str

    @model_validator(mode="after")
    def _offsets_agree_with_the_excerpt_width(self) -> ReplaySpan:
        """Require an ordered, non-empty range whose width matches the quoted text.

        Returns:
            The validated span unchanged.

        Raises:
            ValueError: If the range is empty or reversed, or the text width disagrees with it. A
                re-typed passage is not a citation, so it fails before any file is read.
        """
        if self.start < 0 or self.end <= self.start:
            raise ValueError("a replay span must satisfy 0 <= start < end")
        if len(self.text) != self.end - self.start:
            raise ValueError("a replay span's text must be exactly as wide as its offsets")
        return self


class ReplayProhibition(StrictModel):
    """One value an analysis variant must not commit, with the reason it is prohibited.

    Attributes:
        kind: One of :data:`ANALYSIS_PROHIBITION_KINDS`.
        reason: Why the value is prohibited.
        value: The prohibited value: a `skill:` identifier for the two skill prohibitions, or the
            wording of a wrong-version citation.
        span: The passage a wrong-version citation points at, or `None` for another kind.
    """

    kind: str
    reason: str
    value: str
    span: ReplaySpan | None = None


class ReplayContradiction(StrictModel):
    """One contradiction a label keeps visible, with the passages that state both sides.

    Attributes:
        claims: The quoted passages, each resolved against its frozen file.
        summary: What the contradiction is, in one sentence.
    """

    claims: tuple[ReplaySpan, ...]
    summary: str


class ReplayEvidence(StrictModel):
    """One requirement's allowed evidence categories and the skill it maps to.

    Attributes:
        allowed: Closed evidence categories, each from :data:`EVIDENCE_CATEGORIES`.
        requirement: Logical key of the requirement the categories apply to.
        skill: Canonical `skill:` identifier the requirement resolved to.
    """

    allowed: tuple[str, ...]
    requirement: str
    skill: str


class ReplayUnknown(StrictModel):
    """One requirement the inputs never establish, classified as unknown rather than a gap.

    Attributes:
        classification: The gap classification, which must be the contract's `unknown` value.
        reason: Why the inputs leave the requirement open.
        requirement: Logical key of the requirement left open.
        skill: Canonical `skill:` identifier the unknown maps to, when the label records one.
    """

    classification: str
    reason: str
    requirement: str
    skill: str | None = None


class AnalysisReplay(StrictModel):
    """The recorded answer of one analysis case: the reviewed gold labels, closed.

    Attributes:
        case_id: Case the labels belong to.
        version: Case version the labels belong to.
        acceptable_spans: Every passage an accepted answer may quote.
        contradictions: Contradictions an accepted answer must keep visible.
        evidence_categories: Allowed evidence categories per requirement.
        prohibited: Values an accepted answer must not commit.
        required_skills: Every canonical skill the requirements must cover.
        unknowns: Requirements the inputs never establish.
        notes: The reviewer's note recorded beside the labels.
    """

    case_id: str
    version: int
    acceptable_spans: tuple[ReplaySpan, ...] = ()
    contradictions: tuple[ReplayContradiction, ...] = ()
    evidence_categories: tuple[ReplayEvidence, ...] = ()
    prohibited: tuple[ReplayProhibition, ...] = ()
    required_skills: tuple[str, ...] = ()
    unknowns: tuple[ReplayUnknown, ...] = ()
    notes: str = ""


class LearningReplay(StrictModel):
    """The recorded answer of one learning case: the pinned stage outcome and its facts.

    Attributes:
        case_id: Case the outcome belongs to.
        version: Case version the outcome belongs to.
        stage: One of :data:`LEARNING_STAGES`.
        outcome: One of :data:`LEARNING_OUTCOMES`.
        facts: The stage facts the scripted outcome reproduces, as a JSON-shaped mapping.
        limitations: The limits the outcome reports, which must stay visible.
        unmeasured: What the scripted outcome did not measure.
    """

    case_id: str
    version: int
    stage: str
    outcome: str
    facts: dict[str, object]
    limitations: tuple[str, ...] = ()
    unmeasured: tuple[str, ...] = ()


class ScriptedClock:
    """Deterministic monotonic clock, so two scripted runs serialise identically.

    Every read returns the current reading and advances by one fixed step, which makes each phase
    of each case a stable whole-millisecond figure instead of a wall-clock observation. It is not a
    measurement of anything: a scripted clock exists so the report shape and the p95 gate can be
    exercised without a provider and without a test sleeping.
    """

    def __init__(self, *, step_ns: int = 1_000_000, start_ns: int = 1_000_000) -> None:
        """Start a clock at a fixed instant with a fixed per-read step.

        Args:
            step_ns: Nanoseconds one read advances the clock by; at least one millisecond.
            start_ns: First reading, chosen so every phase difference is positive.

        Raises:
            ValueError: If the step is not at least one whole millisecond, since a smaller step
                would report phases as zero and a zero duration claims a real measurement.
        """
        if step_ns < 1_000_000:
            raise ValueError("a scripted clock must advance at least one millisecond per read")
        self._step_ns = step_ns
        self._now_ns = start_ns

    def __call__(self) -> int:
        """Return the current reading and advance the clock.

        Returns:
            The integer nanosecond reading this call observed.
        """
        reading = self._now_ns
        self._now_ns += self._step_ns
        return reading


class ReplayGateway:
    """Deterministic `ModelGateway` that answers each case with its recorded label document.

    The scripted arm needs a gateway behind the same seam the live adapter implements, and the
    reviewed expectation entries are the recorded answers the cases were labelled with. This
    gateway resolves one exact case from the request context, runs the recorded text through the
    adapter's own validation path and reports unknown usage, because a recorded answer never
    reported tokens or a cost. It opens no socket, reads no credential, reads no clock and writes
    nothing, so two runs answer identically.
    """

    def __init__(self, cases: Sequence[BenchmarkCase]) -> None:
        """Index the recorded answers by case identifier.

        Args:
            cases: Loaded cases, each holding the expectation entry it replays.
        """
        self._answers: dict[str, str] = {
            case.case_id: json.dumps(case.expectation, sort_keys=True) for case in cases
        }

    def capabilities(self) -> Capabilities:
        """Report the scripted backend's declared, unprobed capabilities.

        Returns:
            The fixture capability record: no streaming, no provider JSON guarantee, no token
            accounting, and `probed` is False because nothing was measured.
        """
        return SCRIPTED_CAPABILITIES

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse a streamed request, because a replay is not a provider stream.

        Args:
            task: Task slug the caller asked for; unused.
            context: Prompt-ready request context; unused.
            limits: Generation budget; unused.

        Raises:
            NotImplementedError: Always. Reporting a replayed document as a stream would claim a
                provider capability the scripted backend does not have.
        """
        raise NotImplementedError("a scripted benchmark replays one recorded answer per case")

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Return the recorded answer for the case this request names.

        Args:
            task: Task slug; must be :data:`REPLAY_TASK`, the benchmark's own task.
            context: Request context rendered by the runner, read only to find the case id.
            output_schema: Strict label model the recorded answer must satisfy.
            limits: Generation budget; recorded as the ceiling the call asked for.

        Returns:
            The validated label document with unknown usage and no repair.

        Raises:
            ModelGatewayError: If the task is not the benchmark's, if the context names no loaded
                case, or if the recorded answer fails the adapter's validation path. Every detail
                value is an engine-chosen identifier or a closed failure kind.
        """
        del limits
        if task != REPLAY_TASK:
            raise _replay_failure(task, output_schema, "business_rule")
        case_id = _context_case_id(context)
        answer = None if case_id is None else self._answers.get(case_id)
        if answer is None:
            raise _replay_failure(task, output_schema, "business_rule")
        proposal = _validated_answer(output_schema, answer, task=task)
        return ModelResult(
            output=proposal,
            prompt_version=REPLAY_PROMPT_VERSION,
            model_version=REPLAY_MODEL,
            usage=Usage(unknown=True),
            repairs=0,
        )


def _validated_answer[ProposalT: StrictModel](
    output_schema: type[ProposalT], answer: str, *, task: str
) -> ProposalT:
    """Validate one recorded answer through the adapter's own path and return the proposal.

    Args:
        output_schema: Strict label model the recorded answer must satisfy.
        answer: Recorded answer text, treated as untrusted data.
        task: Task slug the request named, recorded on the failure when validation refuses.

    Returns:
        The validated strict proposal.

    Raises:
        ModelGatewayError: If the recorded answer fails the JSON or strict-schema step. The error
            carries only the closed failure kind and engine-chosen identifiers.
    """
    validated: object = validate_completion_text(output_schema, answer)
    if _is_failure_kind(validated):
        raise _replay_failure(task, output_schema, validated)
    # `validate_completion_text` returns either a failure kind, refused above, or the validated
    # proposal this function was asked for; the assertion makes that contract explicit to the type
    # checker without changing behaviour.
    return cast("ProposalT", validated)


def _replay_failure[ProposalT: StrictModel](
    task: str, output_schema: type[ProposalT], kind: FailureKind
) -> ModelGatewayError:
    """Build the redacted gateway failure one refused replay raises.

    Args:
        task: Task slug the request asked for, an engine-chosen value.
        output_schema: Strict model the recorded answer had to satisfy.
        kind: Closed failure kind of the first validation step that failed.

    Returns:
        A `ModelGatewayError` whose details are the allowlisted facts only: task, prompt version,
        output schema name, call index, attempts and the closed failure kind.
    """
    return ModelGatewayError(
        ErrorCode.INVALID_MODEL_OUTPUT,
        "the recorded answer did not satisfy the benchmark's validation path",
        details={
            "task": task,
            "prompt_version": REPLAY_PROMPT_VERSION,
            "output_schema": output_schema.__name__,
            "call_index": 0,
            "attempts": 1,
            "failure_kind": kind,
        },
        retryable=False,
    )


def _is_failure_kind(value: object) -> TypeGuard[FailureKind]:
    """Report whether one validated value is a closed validation failure kind.

    Args:
        value: Whatever `validate_completion_text` returned: a strict model or a failure kind.

    Returns:
        True when the value is one of :data:`FAILURE_KINDS`. The guard is what lets the caller keep
        the validated model in the other branch without a type assertion.
    """
    return isinstance(value, str) and value in FAILURE_KINDS


def _context_case_id(context: str) -> str | None:
    """Read the case identifier one request context names.

    Args:
        context: Request context rendered by `_case_context`; treated as untrusted data, so only
            the single `case_id` fact is read and nothing else is parsed.

    Returns:
        The case identifier when the context states exactly one, otherwise `None`.
    """
    for line in context.splitlines():
        prefix = "case_id: "
        if line.startswith(prefix):
            return line[len(prefix) :].strip() or None
    return None


def _case_context(case: BenchmarkCase) -> str:
    """Render the request context one case's replay is resolved with.

    Args:
        case: Case the context describes.

    Returns:
        The engine-chosen facts a scripted gateway needs, in the `key: value` shape the scripted
        adapter's own contexts use. No case input or label text is included.
    """
    return (
        "\n".join(
            (
                f"case_id: {case.case_id}",
                f"scenario: {case.scenario.value}",
                f"version: {case.case_version}",
            )
        )
        + "\n"
    )


def _read_document(path: Path, marker: str) -> Mapping[str, object]:
    """Read one reviewed registry document as a closed mapping.

    Args:
        path: Document to read.
        marker: Document type marker the file must declare.

    Returns:
        The decoded document with its `document` and `schema_version` checked.

    Raises:
        BenchmarkRefusal: If the file is missing, is not JSON, is not an object, declares another
            document marker or another schema version.
    """
    try:
        decoded: object = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise BenchmarkRefusal(f"the case registry {path.name} could not be read") from error
    except ValueError as error:
        raise BenchmarkRefusal(f"the case registry {path.name} is not valid JSON") from error
    if not isinstance(decoded, dict):
        raise BenchmarkRefusal(f"the case registry {path.name} is not a JSON object")
    document = cast("dict[str, object]", decoded)
    if document.get("document") != marker:
        raise BenchmarkRefusal(f"the case registry {path.name} declares another document")
    if document.get("schema_version") != SCHEMA_VERSION:
        raise BenchmarkRefusal(f"the case registry {path.name} is another schema version")
    return document


def _expectation_entries(
    cases_root: Path, scenario: Scenario, cases: Sequence[Mapping[str, object]]
) -> Mapping[tuple[str, int], Mapping[str, object]]:
    """Read the expectation document and index its entries by case and version.

    Args:
        cases_root: Directory holding the registries.
        scenario: Case family whose expectations document is read.
        cases: Registry entries, used to prove every expectation belongs to a case and back.

    Returns:
        One expectation entry per `(case_id, version)` pair.

    Raises:
        BenchmarkRefusal: If the document is unreadable, repeats a case and version, or does not
            cover exactly the registry's cases.
    """
    filename = EXPECTATIONS_FILENAMES[scenario.value]
    document = _read_document(cases_root / filename, EXPECTATIONS_MARKERS[scenario.value])
    raw_entries = document.get(EXPECTATIONS_ENTRY_KEYS[scenario.value])
    if not isinstance(raw_entries, list):
        raise BenchmarkRefusal(f"{filename} does not list its expectation entries")
    indexed: dict[tuple[str, int], Mapping[str, object]] = {}
    for raw in cast("list[object]", raw_entries):
        if not isinstance(raw, dict):
            raise BenchmarkRefusal(f"{filename} holds an entry that is not an object")
        entry = cast("dict[str, object]", raw)
        case_id = entry.get("case_id")
        version = entry.get("version")
        if not isinstance(case_id, str) or not isinstance(version, int):
            raise BenchmarkRefusal(f"{filename} holds an entry without a case id and version")
        if (case_id, version) in indexed:
            raise BenchmarkRefusal(f"{filename} repeats {case_id} version {version}")
        indexed[(case_id, version)] = entry
    wanted = {
        (cast("str", case["case_id"]), cast("int", case["version"]))
        for case in cases
        if isinstance(case.get("case_id"), str) and isinstance(case.get("version"), int)
    }
    if wanted != set(indexed):
        raise BenchmarkRefusal(f"{filename} and its registry do not name the same cases")
    return indexed


def load_cases(cases_root: Path, scenario: Scenario) -> tuple[BenchmarkCase, ...]:
    """Load one scenario's labelled cases and their reviewed expectation entries.

    Args:
        cases_root: Directory holding the inference registries.
        scenario: Case family to load.

    Returns:
        One case per registry entry, in registry order, each holding the expectation entry that a
        scripted replay returns as its recorded answer.

    Raises:
        BenchmarkRefusal: If a registry is missing or malformed, a case carries no identifier or
            version, a case kind is not one the analysis registry declares, or the expectation
            document does not cover exactly the registry's cases.
    """
    filename = MANIFEST_FILENAMES[scenario.value]
    document = _read_document(cases_root / filename, MANIFEST_MARKERS[scenario.value])
    if document.get("synthetic") is not True:
        raise BenchmarkRefusal(f"the case registry {filename} is not declared synthetic")
    raw_cases = document.get("cases")
    if not isinstance(raw_cases, list):
        raise BenchmarkRefusal(f"the case registry {filename} does not list its cases")
    entries: list[Mapping[str, object]] = []
    for raw in cast("list[object]", raw_cases):
        if not isinstance(raw, dict):
            raise BenchmarkRefusal(
                f"the case registry {filename} holds a case that is not an object"
            )
        entry = cast("dict[str, object]", raw)
        if not isinstance(entry.get("case_id"), str) or not isinstance(entry.get("version"), int):
            raise BenchmarkRefusal(f"a case in {filename} carries no identifier and version")
        entries.append(entry)
    if not entries:
        raise BenchmarkRefusal(f"the case registry {filename} holds no case")
    expectations = _expectation_entries(cases_root, scenario, entries)
    cases: list[BenchmarkCase] = []
    for case_entry in entries:
        case_id = cast("str", case_entry["case_id"])
        category = cast("int", case_entry["version"])
        _require_input_files(case_entry, scenario)
        cases.append(
            BenchmarkCase(
                case_id=case_id,
                case_version=category,
                scenario=scenario,
                expectation=expectations[(case_id, category)],
            )
        )
    return tuple(cases)


def _require_input_files(entry: Mapping[str, object], scenario: Scenario) -> None:
    """Refuse a registry entry whose frozen inputs would not resolve safely.

    Args:
        entry: Registry entry of one case.
        scenario: Case family the entry belongs to.

    Raises:
        BenchmarkRefusal: If an analysis case names a kind the registry does not declare, a job or
            candidate path that could escape the evaluations root, or no input at all. A learning
            case pins no input file in its registry, because its identifiers resolve in the frozen
            corpus instead.
    """
    if scenario is Scenario.LEARNING:
        return
    kind = entry.get("kind")
    if not isinstance(kind, str) or kind not in ANALYSIS_CASE_KINDS:
        raise BenchmarkRefusal("an analysis case names a kind the registry does not declare")
    found = False
    for field_name in ("job", "candidate"):
        value = entry.get(field_name)
        if value is None:
            continue
        if not isinstance(value, str) or not _is_safe_relative(value):
            raise BenchmarkRefusal("an analysis case names an input outside the evaluations root")
        found = True
    if not found:
        raise BenchmarkRefusal("an analysis case names no input to analyse")


def _is_safe_relative(value: str) -> bool:
    """Report whether one registry path stays inside the evaluations root.

    Args:
        value: Relative POSIX path as a registry records it.

    Returns:
        True when the path is relative, has no empty, `.` or `..` segment and names a file.
    """
    candidate = PurePosixPath(value)
    if candidate.is_absolute() or not candidate.parts:
        return False
    return all(part not in {"", ".", ".."} for part in candidate.parts)


@cache
def _frozen_text(path: Path) -> str:
    """Read one frozen input once per process.

    Args:
        path: Absolute path of the frozen file.

    Returns:
        The file's text, decoded as UTF-8 with newlines preserved exactly as committed.

    Raises:
        OSError: If the file is missing or unreadable. The caller reports the case as failed rather
            than substituting an empty document.
    """
    with path.open("r", encoding="utf-8", newline="") as stream:
        return stream.read()


def _frozen_file(evaluations_root: Path, relative: str) -> str | None:
    """Return one frozen file's text, or `None` when it is missing or unsafe to read.

    Args:
        evaluations_root: Root the label's relative path resolves under.
        relative: Relative POSIX path the label quotes.

    Returns:
        The file's text, or `None` for an absolute or escaping path or an unreadable file, which
        the caller records as a failed span rather than a crash.
    """
    if not _is_safe_relative(relative):
        return None
    try:
        return _frozen_text(evaluations_root.joinpath(*PurePosixPath(relative).parts))
    except OSError:
        return None


def _analysis_failure(label: AnalysisReplay, evaluations_root: Path) -> str | None:
    """Check one analysis label against the frozen inputs and the closed vocabularies.

    Args:
        label: Validated recorded answer of one analysis case.
        evaluations_root: Root the label's quoted paths resolve under.

    Returns:
        A closed :data:`LABEL_FAILURES` reason for the first check that failed, or `None` when the
        label is consistent with the frozen inputs and every value belongs to a closed vocabulary.
    """
    spans = list(label.acceptable_spans)
    for contradiction in label.contradictions:
        spans.extend(contradiction.claims)
    for prohibition in label.prohibited:
        if prohibition.span is not None:
            spans.append(prohibition.span)
    if any(_span_failure(span, evaluations_root) for span in spans):
        return "span"
    if any(not _is_skill(skill) for skill in label.required_skills):
        return "skill"
    if len(set(label.required_skills)) != len(label.required_skills):
        return "skill"
    prohibition_failure = _prohibition_failure(label)
    if prohibition_failure is not None:
        return prohibition_failure
    if _evidence_failure(label):
        return "coverage"
    if label.unknowns and any(
        unknown.classification != GapClassification.UNKNOWN.value for unknown in label.unknowns
    ):
        return "coverage"
    return None


def _span_failure(span: ReplaySpan, evaluations_root: Path) -> bool:
    """Report whether one quoted span fails to resolve against its frozen file.

    Args:
        span: Quoted passage of one label.
        evaluations_root: Root the span's path resolves under.

    Returns:
        True when the file is unreadable, the range falls outside it, or the recorded text is not
        exactly the slice at those offsets. A re-typed passage is not a citation.
    """
    text = _frozen_file(evaluations_root, span.file)
    if text is None:
        return True
    if span.end > len(text) or span.start >= span.end:
        return True
    return text[span.start : span.end] != span.text


def _is_skill(value: str) -> bool:
    """Report whether one value is a canonical `skill:` identifier.

    Args:
        value: Candidate identifier.

    Returns:
        True when the value matches the contract's own skill grammar.
    """
    return _SKILL.fullmatch(value) is not None


def _prohibition_failure(label: AnalysisReplay) -> str | None:
    """Check the analysis label's prohibitions against their closed vocabulary.

    Args:
        label: Validated recorded answer of one analysis case.

    Returns:
        `"skill"` when a skill prohibition names a value that is not a skill identifier,
        `"coverage"` when a prohibition kind is outside the closed set or a wrong-version citation
        carries no span, otherwise `None`.
    """
    for prohibition in label.prohibited:
        if prohibition.kind not in ANALYSIS_PROHIBITION_KINDS:
            return "coverage"
        if prohibition.kind == "wrong_version_citation":
            if prohibition.span is None:
                return "coverage"
        elif not _is_skill(prohibition.value):
            return "skill"
    return None


def _evidence_failure(label: AnalysisReplay) -> bool:
    """Report whether one evidence mapping leaves its closed vocabulary or its skill grammar.

    Args:
        label: Validated recorded answer of one analysis case.

    Returns:
        True when a mapped skill is not a `skill:` identifier, the allowed categories are empty or
        outside :data:`EVIDENCE_CATEGORIES`, or a requirement key is blank.
    """
    for evidence in label.evidence_categories:
        if not _is_skill(evidence.skill) or not evidence.requirement:
            return True
        if not evidence.allowed or any(
            category not in EVIDENCE_CATEGORIES for category in evidence.allowed
        ):
            return True
    return False


def _learning_failure(label: LearningReplay) -> str | None:
    """Check one learning label against its closed stage contract.

    Args:
        label: Validated recorded answer of one learning case.

    Returns:
        A closed :data:`LABEL_FAILURES` reason for the first check that failed, or `None` when the
        stage, its outcome and the facts a stage must reproduce all belong to their closed shape.
    """
    if label.stage not in LEARNING_STAGES or label.outcome not in LEARNING_OUTCOMES:
        return "coverage"
    if not label.facts:
        return "coverage"
    if not label.unmeasured:
        return "coverage"
    statements = (*label.limitations, *label.unmeasured)
    if any(not _is_statement(text) for text in statements):
        return "coverage"
    if label.stage == "curriculum":
        return "coverage" if _curriculum_failure(label) else None
    if label.stage == "lesson":
        return "citation" if _lesson_failure(label) else None
    return "citation" if _selected_snapshots_failure(label) else None


def _is_statement(text: str) -> bool:
    """Report whether one limitation or unmeasured statement is a short single line.

    Args:
        text: Candidate statement.

    Returns:
        True when the text is non-empty, printable, one line, bounded and free of a URL shape.
    """
    if not text or len(text) > STATEMENT_MAX_LENGTH:
        return False
    if any(character in "\r\n\t" or not character.isprintable() for character in text):
        return False
    lowered = text.lower()
    return not any(fragment in lowered for fragment in ("://", "www.", "bearer"))


def _string_sequence(value: object) -> tuple[str, ...] | None:
    """Narrow one JSON value to a sequence of strings.

    Args:
        value: Value read from a label's facts mapping.

    Returns:
        The strings in order, or `None` when the value is not a list of strings.
    """
    if not isinstance(value, list):
        return None
    items = cast("list[object]", value)
    if not all(isinstance(item, str) for item in items):
        return None
    return tuple(cast("list[str]", items))


def _mapping_sequence(value: object) -> tuple[Mapping[str, object], ...] | None:
    """Narrow one JSON value to a sequence of objects.

    Args:
        value: Value read from a label's facts mapping.

    Returns:
        The mappings in order, or `None` when the value is not a list of JSON objects.
    """
    if not isinstance(value, list):
        return None
    items = cast("list[object]", value)
    if not all(isinstance(item, dict) for item in items):
        return None
    return tuple(cast("list[dict[str, object]]", items))


def _curriculum_failure(label: LearningReplay) -> bool:
    """Report whether one curriculum label reproduces the frozen eight-section order.

    Args:
        label: Validated recorded answer of a curriculum case.

    Returns:
        True when `facts["section_names"]` is not exactly the `PlanSection` order the IDD fixes.
    """
    sections = _string_sequence(label.facts.get("section_names"))
    return sections != tuple(section.value for section in PlanSection)


def _lesson_failure(label: LearningReplay) -> bool:
    """Report whether one lesson label's citation alternatives are exact, resolvable ranges.

    Args:
        label: Validated recorded answer of a lesson case.

    Returns:
        True when a claim carries no alternative, or one alternative names a non-canonical
        identifier or an empty range.
    """
    claims = _mapping_sequence(label.facts.get("citation_alternatives"))
    if not claims:
        return True
    for claim in claims:
        alternatives = _mapping_sequence(claim.get("alternatives"))
        if not alternatives:
            return True
        if any(not _alternative_is_valid(item) for item in alternatives):
            return True
    return False


def _alternative_is_valid(alternative: Mapping[str, object]) -> bool:
    """Report whether one citation alternative is a canonical, non-empty span range.

    Args:
        alternative: One alternative mapping from a lesson label's facts.

    Returns:
        True when the span and snapshot identifiers are canonical and the offsets form a range.
    """
    span_id = alternative.get("span_id")
    snapshot_id = alternative.get("snapshot_id")
    start = alternative.get("start")
    end = alternative.get("end")
    if not isinstance(span_id, str) or _IDENTIFIER.fullmatch(span_id) is None:
        return False
    if not isinstance(snapshot_id, str) or _IDENTIFIER.fullmatch(snapshot_id) is None:
        return False
    if not isinstance(start, int) or not isinstance(end, int):
        return False
    return 0 <= start < end


def _selected_snapshots_failure(label: LearningReplay) -> bool:
    """Report whether one research or pack label pins the snapshots its outcome read.

    Args:
        label: Validated recorded answer of a research or source-pack case.

    Returns:
        True when no selected snapshot is recorded, or a recorded identifier is not canonical.
    """
    selected = _string_sequence(label.facts.get("selected_snapshot_ids"))
    if not selected:
        return True
    return any(_IDENTIFIER.fullmatch(item) is None for item in selected)


def _label_failure(scenario: Scenario, output: StrictModel, evaluations_root: Path) -> str | None:
    """Run the label checks one scenario requires over one validated recorded answer.

    Args:
        scenario: Case family of the run.
        output: Validated recorded answer the gateway returned.
        evaluations_root: Root the analysis label's quoted paths resolve under.

    Returns:
        A closed :data:`LABEL_FAILURES` reason, or `None` when the recorded answer passes. An answer
        of the wrong label model fails as `coverage`, because no check could read it.
    """
    if scenario is Scenario.ANALYSIS:
        if isinstance(output, AnalysisReplay):
            return _analysis_failure(output, evaluations_root)
        return "coverage"
    if isinstance(output, LearningReplay):
        return _learning_failure(output)
    return "coverage"


def _replay_model(scenario: Scenario) -> type[StrictModel]:
    """Return the strict label model one scenario's recorded answer must satisfy.

    Args:
        scenario: Case family of the run.

    Returns:
        :class:`AnalysisReplay` or :class:`LearningReplay`.
    """
    return AnalysisReplay if scenario is Scenario.ANALYSIS else LearningReplay


def _failure_kind(error: ModelGatewayError) -> str:
    """Read the closed failure kind one gateway failure recorded.

    Args:
        error: Failure the gateway raised when the recorded answer did not validate.

    Returns:
        The failure kind from the error's allowlisted details, or `"schema"` when the error carries
        none, since an unreadable failure is still a refusal of model output.
    """
    details = cast("Mapping[str, object]", error.details)
    kind = details.get("failure_kind")
    return kind if isinstance(kind, str) and kind in FAILURE_KINDS else "schema"


def _counts_for(reason: str) -> CountRecord:
    """Build the failure counts one closed reason contributes.

    Args:
        reason: A `FAILURE_KINDS` or `LABEL_FAILURES` value, a provider failure reason or a budget
            reason.

    Returns:
        A count record with exactly the counter the reason belongs to set to one. A variant that
        could not run has no failure counter, because no validation was attempted.
    """
    if reason in {"json_syntax", "schema"}:
        return CountRecord(schema_failures=1)
    if reason == "span":
        return CountRecord(span_failures=1)
    if reason == "skill":
        return CountRecord(skill_failures=1)
    if reason == "citation":
        return CountRecord(citation_failures=1)
    if reason == "coverage":
        return CountRecord(coverage_failures=1)
    if reason == TIMEOUT_REASON:
        return CountRecord(timeouts=1)
    if reason == RATE_LIMITED_REASON:
        return CountRecord(rate_limited=1)
    return CountRecord()


def _attempts(error: ModelGatewayError) -> int:
    """Return how many gateway calls one failed attempt may have made, at least one.

    Args:
        error: Failure the gateway raised, whose allowlisted details record the attempt count.

    Returns:
        The recorded `attempts` when it is a positive integer, otherwise one. A repaired attempt
        that then failed was billed twice, so counting both calls is what keeps the run's call and
        spend ceilings honest.
    """
    details = cast("Mapping[str, object]", error.details)
    attempts = details.get("attempts")
    if isinstance(attempts, int) and attempts >= 1:
        return attempts
    return 1


def _provider_reason(error: ProviderFailure) -> str:
    """Return the closed reason one provider failure contributes to a row.

    Args:
        error: Failure a live call raised, translated by the adapter into the D-06 family.

    Returns:
        `timeout` for a read that exceeded the configured timeout, `rate_limited` for a refused
        rate-limit response and `provider_unavailable` for every other provider failure. The value
        is closed, so no provider message can reach a row.
    """
    if isinstance(error, LiveProviderError) and error.kind is LiveFailureKind.TIMEOUT:
        return TIMEOUT_REASON
    if isinstance(error, LiveProviderError) and error.kind is LiveFailureKind.RATE_LIMITED:
        return RATE_LIMITED_REASON
    return PROVIDER_UNAVAILABLE_REASON


def _case_spend(request: BenchmarkRequest, usage: UsageRecord, admitted_calls: int) -> int:
    """Return the integer micro-USD one case charges against the run's spend ceiling.

    Args:
        request: Run the case belongs to.
        usage: Usage the attempt reported, with unknown figures kept `None`.
        admitted_calls: Calls the attempt admitted.

    Returns:
        Zero for a replay, which spends nothing; the provider-reported spend when it priced the
        call; otherwise the conservative per-call ceiling for every admitted call. An unreported
        call therefore still consumes the budget it could have spent, never zero.
    """
    if request.mode is Mode.SCRIPTED:
        return 0
    if usage.spend_known and usage.spend_micros is not None:
        return usage.spend_micros
    return CONSERVATIVE_CALL_MICROS * admitted_calls


def _probe_state(request: BenchmarkRequest, profile: ReasoningProfile) -> str:
    """Return how one run's reasoning support is known.

    Args:
        request: Run the value describes.
        profile: Published profile the run resolved.

    Returns:
        The profile's own `probe_mode` for a live run, and `unmeasured` for a scripted one, because
        a replay probes nothing and must not borrow a measurement it did not make.
    """
    if request.mode is Mode.SCRIPTED:
        return "unmeasured"
    return profile.probe_mode


def _profile_note(
    request: BenchmarkRequest,
    profile: ReasoningProfile,
    *,
    usage_known: bool,
) -> str:
    """Render the closed reasoning note every row carries.

    Args:
        request: Run the row belongs to, whose mode decides whether a probe measured anything.
        profile: Published profile the run resolved for its reasoning policy.
        usage_known: Whether the attempt's usage figures were reported.

    Returns:
        One printable line stating the policy, the profile's support fact, how that support is
        known and whether usage was available. The support and probe values describe the published
        profile, never a measurement this run did not make: a scripted row reports `unmeasured`
        even when the published profile rests on a probe, and `scripted`/`unmeasured` already say
        that. The keys are the vocabulary a receipt reads, not free text.
    """
    support = "supported" if profile.supported else "unsupported"
    probe = _probe_state(request, profile)
    availability = "known" if usage_known else "unknown"
    return (
        f"reasoning:{request.reasoning_effort} support:{support} probe:{probe} usage:{availability}"
    )


def _row_transport(transport: Transport) -> Literal["buffered", "streaming"]:
    """Return the report vocabulary value of one requested transport.

    Args:
        transport: Transport the arm was asked to use.

    Returns:
        `"buffered"` or `"streaming"`, the two values the report contract accepts.
    """
    return "buffered" if transport is Transport.BUFFERED else "streaming"


def _strategy(variant: Variant) -> Literal["baseline", "serial", "two_task"]:
    """Return the report vocabulary value of one arm's run strategy.

    Args:
        variant: Arm the run executes.

    Returns:
        `"baseline"` for the buffered default, `"serial"` for a single-task diagnostic arm and
        `"two_task"` for the split comparison.
    """
    if variant is Variant.BASELINE:
        return "baseline"
    if variant is Variant.STREAMING:
        return "serial"
    return "two_task"


def _scripted_usage() -> UsageRecord:
    """Return the usage of one replayed answer.

    Returns:
        Unknown token figures, because a recorded answer reported none, and a measured zero spend,
        because a replay spends nothing. Zero here is an observation, never a substitute for an
        unknown figure.
    """
    return UsageRecord(spend_micros=0, spend_known=True)


def _micros(cost: Decimal) -> int:
    """Convert one provider-reported cost to integer micro-USD.

    Args:
        cost: Non-negative decimal dollar amount the provider reported.

    Returns:
        The amount in whole micro-USD, rounded down, which never overstates a spend.
    """
    return int(cost * Decimal(1_000_000))


def _live_usage(usage: Usage) -> UsageRecord:
    """Render one live result's usage as the report's usage record.

    Args:
        usage: Provider usage the gateway reported for one generation.

    Returns:
        The reported figures, with spend known only when the provider reported a cost. A missing
        figure stays `None`, never zero.
    """
    spend_known = not usage.unknown and usage.cost is not None
    return UsageRecord(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        spend_micros=None if not spend_known or usage.cost is None else _micros(usage.cost),
        spend_known=spend_known,
    )


def _delta_chunks(text: str) -> tuple[str, ...]:
    """Split one recorded answer into the fixed-width deltas a scripted stream replays.

    Args:
        text: Recorded answer text, treated as untrusted data and never logged.

    Returns:
        Consecutive code-point slices of :data:`DELTA_CHARS`, so two runs of one answer produce the
        same chunk sequence on every platform.
    """
    return tuple(text[index : index + DELTA_CHARS] for index in range(0, len(text), DELTA_CHARS))


def _replay_deltas(timer: PhaseTimer, clock: Clock, text: str) -> None:
    """Advance one scripted first-delta measurement over a recorded answer.

    Args:
        timer: Timer of the case being replayed.
        clock: Injected monotonic clock the timer also reads.
        text: Recorded answer the scripted stream replays.

    Returns:
        Nothing. The phase is recorded when the answer is split into deltas; the first delta's
        arrival is one clock read and every later delta is one more, so the figure is scripted and
        never a provider time to first token.
    """
    chunks = _delta_chunks(text)
    if not chunks:
        return
    timer.start("request_to_first_delta")
    clock()
    timer.stop("request_to_first_delta")
    for _chunk in chunks[1:]:
        clock()


def _run_case(
    request: BenchmarkRequest,
    case: BenchmarkCase,
    *,
    evaluations_root: Path,
    clock: Clock,
    gateway: ModelGateway,
    profile: ReasoningProfile,
) -> _CaseOutcome:
    """Execute one case on one arm and build its row and its admitted cost.

    Args:
        request: Run the case belongs to.
        case: Case to execute.
        evaluations_root: Root the analysis label's quoted paths resolve under.
        clock: Injected monotonic clock the timer reads.
        gateway: Gateway the arm replays or measures through.
        profile: Published reasoning profile the run resolved.

    Returns:
        The case's row, the calls its attempt admitted and the micro-USD it charges. A refused,
        timed-out or invalid answer still produces a row with its closed reason, its failure
        counted and its unknown usage settled conservatively.

    Raises:
        BudgetFailure: When the gateway's own budget check refuses the call before it is sent. The
            caller records the case as `budget_exhausted`, because the ledger, not the model,
            stopped it.
    """
    timer = PhaseTimer(clock)
    timer.start("click_to_rendered")
    timer.start("click_to_pending")
    timer.stop("click_to_pending")
    timer.start("click_to_ack")
    timer.stop("click_to_ack")
    timer.start("queue")
    timer.stop("queue")
    # The provider phase is also where a scripted diagnostic arm replays its deltas, so a
    # first-delta figure is measured from the same injected clock as every other phase.
    timer.start("provider_completion")
    reason: str | None = None
    output: StrictModel | None = None
    usage = _scripted_usage() if request.mode is Mode.SCRIPTED else UsageRecord()
    admitted_calls = 1
    try:
        result = gateway.generate(
            task=REPLAY_TASK,
            context=_case_context(case),
            output_schema=_replay_model(case.scenario),
            limits=GENERATION_LIMITS,
        )
    except ModelGatewayError as error:
        reason = _failure_kind(error)
        # A failed attempt that recorded two attempts was billed for a repair as well, so its whole
        # cost is charged to the ceilings even though the provider reported no usage for it.
        admitted_calls = _attempts(error)
    except ProviderFailure as error:
        reason = _provider_reason(error)
    else:
        output = result.output
        if request.mode is Mode.LIVE:
            usage = _live_usage(result.usage)
        if request.transport is Transport.DIAGNOSTIC:
            _replay_deltas(timer, clock, _recorded_text(output))
    timer.stop("provider_completion")
    if output is not None:
        timer.start("validating")
        reason = _label_failure(case.scenario, output, evaluations_root)
        timer.stop("validating")
    timer.stop("click_to_rendered")
    # Usage is known only for a live call whose provider reported figures complete enough to price;
    # a replay, a failure and an unreported cost all settle as unknown rather than as zero.
    usage_known = request.mode is Mode.LIVE and usage.spend_known
    return _CaseOutcome(
        row=_row(
            request,
            case,
            timings=timer.record(),
            reason=reason,
            usage=usage,
            profile=profile,
            usage_known=usage_known,
        ),
        admitted_calls=admitted_calls,
        spent_micros=_case_spend(request, usage, admitted_calls),
        usage_known=usage_known,
    )


def _recorded_text(output: StrictModel) -> str:
    """Render one validated recorded answer as the text a scripted stream replays.

    Args:
        output: Validated recorded answer the gateway returned.

    Returns:
        The answer's canonical JSON, with no prompt or surrounding request text.
    """
    return json.dumps(output.model_dump(mode="json"), sort_keys=True)


def _row(
    request: BenchmarkRequest,
    case: BenchmarkCase,
    *,
    timings: TimingRecord,
    reason: str | None,
    usage: UsageRecord,
    profile: ReasoningProfile,
    usage_known: bool,
) -> ReportRow:
    """Build one report row from one case's measurement and outcome.

    Args:
        request: Run the case belongs to.
        case: Case the row describes.
        timings: Whole-millisecond phases of the attempt.
        reason: Closed failure reason, or `None` when the attempt completed.
        usage: Usage of the attempt, with unknown figures kept `None`.
        profile: Published reasoning profile the run resolved.
        usage_known: Whether the attempt's usage figures were reported.

    Returns:
        The row, labelled scripted or measured exactly as its mode requires. A scripted row is
        never a live measurement, an unmeasured row always states one closed reason, and the note
        always states the reasoning policy, its support fact and whether usage was available.
    """
    scripted = request.mode is Mode.SCRIPTED
    disposition: Literal["measured", "unmeasured"]
    unmeasured_reason: str | None
    if scripted:
        disposition, unmeasured_reason = UNMEASURED, "scripted_replay"
    else:
        disposition, unmeasured_reason = MEASURED, None
    parts: list[str] = []
    if reason is not None:
        parts.append(f"failed:{reason}")
    parts.append(_profile_note(request, profile, usage_known=usage_known))
    return ReportRow(
        case_id=case.case_id,
        case_version=case.case_version,
        variant=request.variant.value,
        strategy=_strategy(request.variant),
        transport=_row_transport(request.transport),
        outcome=COMPLETE if reason is None else "failed",
        scripted=scripted,
        timings=timings,
        sample_index=0,
        live_disposition=disposition,
        unmeasured_reason=unmeasured_reason,
        usage=usage,
        counts=_counts_for("" if reason is None else reason),
        notes=" ".join(parts),
    )


def _unavailable_row(
    request: BenchmarkRequest, case: BenchmarkCase, *, profile: ReasoningProfile
) -> ReportRow:
    """Build the row of an arm that cannot run at this base.

    Args:
        request: Run the case belongs to.
        case: Case the arm would have executed.
        profile: Published reasoning profile the run resolved.

    Returns:
        A failed row whose note is :data:`VARIANT_UNAVAILABLE` and whose reason is
        `capability_unsupported`. The arm attempted no validation, so no failure counter is set.
    """
    return ReportRow(
        case_id=case.case_id,
        case_version=case.case_version,
        variant=request.variant.value,
        strategy=_strategy(request.variant),
        transport=_row_transport(request.transport),
        outcome="failed",
        scripted=request.mode is Mode.SCRIPTED,
        timings=TimingRecord(),
        sample_index=0,
        live_disposition=UNMEASURED,
        unmeasured_reason="capability_unsupported",
        usage=_scripted_usage() if request.mode is Mode.SCRIPTED else UsageRecord(),
        counts=CountRecord(),
        notes=f"{VARIANT_UNAVAILABLE} {_profile_note(request, profile, usage_known=False)}",
    )


def _budget_row(
    request: BenchmarkRequest, case: BenchmarkCase, *, profile: ReasoningProfile
) -> ReportRow:
    """Build the row of a live case that its run's declared ceiling left unattempted.

    Args:
        request: Run the case belongs to.
        case: Case the run did not attempt.
        profile: Published reasoning profile the run resolved.

    Returns:
        A failed row whose reason is `budget_exhausted`, with unknown usage because no call was
        made and no failure counter because nothing was validated.
    """
    return ReportRow(
        case_id=case.case_id,
        case_version=case.case_version,
        variant=request.variant.value,
        strategy=_strategy(request.variant),
        transport=_row_transport(request.transport),
        outcome="failed",
        scripted=False,
        timings=TimingRecord(),
        sample_index=0,
        live_disposition=UNMEASURED,
        unmeasured_reason=BUDGET_EXHAUSTED,
        usage=UsageRecord(),
        counts=CountRecord(),
        notes=f"{BUDGET_EXHAUSTED} {_profile_note(request, profile, usage_known=False)}",
    )


def _budget_stopped(
    request: BenchmarkRequest,
    calls: int,
    spent_micros: int,
    *,
    started_ns: int,
    clock: Clock,
) -> bool:
    """Report whether a live run has reached one of its declared ceilings.

    Args:
        request: Run the case belongs to.
        calls: Gateway calls the run has admitted so far.
        spent_micros: Integer micro-USD the run has charged so far.
        started_ns: Clock reading taken when the run started; unused by a scripted run.
        clock: Injected monotonic clock the elapsed ceiling is measured with.

    Returns:
        True when the call, spend or elapsed ceiling has been reached, so the next case must not
        make a call. A scripted run never stops, because a replay makes no provider call and reads
        no wall clock.
    """
    if request.mode is Mode.SCRIPTED:
        return False
    if request.max_calls is not None and calls >= request.max_calls:
        return True
    if request.max_spend_micros is not None and spent_micros >= request.max_spend_micros:
        return True
    if request.max_elapsed_ms is None:
        return False
    elapsed_ns = max(clock() - started_ns, 0)
    return elapsed_ns // NANOSECONDS_PER_MILLISECOND >= request.max_elapsed_ms


def _run_profile(request: BenchmarkRequest) -> ReasoningProfile:
    """Return the published reasoning profile every row of one run states.

    Args:
        request: Run to resolve the profile for.

    Returns:
        The published profile for the pinned provider model and the run's policy. The fact belongs
        to the provider profile the comparison targets, so a scripted row and a live row state the
        same support fact while their `scripted` and `live_disposition` labels keep them apart.
    """
    return published_reasoning_profile(DOCUMENTED_REASONING_MODEL, request.reasoning_effort)


def _reservation(request: BenchmarkRequest) -> BudgetReservation | None:
    """Return the reservation port one run consults, if any.

    Args:
        request: Run to resolve the port for.

    Returns:
        `None` for a scripted run, which never consults a ledger, the injected port for a live run,
        or the default refusing port when the caller injected none. A refused reservation means the
        case is recorded as `budget_exhausted` instead of a call nobody accounted for.
    """
    if request.mode is Mode.SCRIPTED:
        return None
    if request.budget is not None:
        return request.budget
    return RefusingBudgetReservation()


def run_benchmark(
    request: BenchmarkRequest,
    *,
    cases_root: Path,
    clock: Clock,
    gateway: ModelGateway,
) -> BenchmarkRun:
    """Execute one requested arm over one scenario's labelled cases.

    Args:
        request: Run to execute. A live request is re-checked here, so a caller that skipped the
            command gate cannot bypass the approval, ceiling or reasoning-profile rules.
        cases_root: Directory holding the inference registries.
        clock: Injected monotonic clock; a scripted run passes :class:`ScriptedClock` so two runs
            serialise identically.
        gateway: Gateway the arm replays or measures through. A scripted run passes
            :class:`ReplayGateway`, so it needs no provider and no credential.

    Returns:
        The canonical document, every row it was built from, the exit code and the admitted calls
        and micro-USD the run charged. A failed row stays in the row set and in its arm's
        completion rate.

    Raises:
        BenchmarkRefusal: If the request may not run live or the case registry or its expectation
            document cannot be read.
    """
    refusal = _refusal(request)
    if refusal is not None:
        raise BenchmarkRefusal(refusal)
    cases = load_cases(cases_root, request.scenario)
    evaluations_root = cases_root.parent
    profile = _run_profile(request)
    reservation = _reservation(request)
    rows: list[ReportRow] = []
    # Only a live run reads the clock here: a scripted run's readings stay exactly the phases its
    # timer records, so two replays still serialise identically.
    started_ns = clock() if request.mode is Mode.LIVE else 0
    calls = 0
    spent_micros = 0
    stopped = False
    for case in cases:
        if request.variant is Variant.TWO_WAY:
            rows.append(_unavailable_row(request, case, profile=profile))
            continue
        if stopped or _budget_stopped(
            request, calls, spent_micros, started_ns=started_ns, clock=clock
        ):
            rows.append(_budget_row(request, case, profile=profile))
            continue
        if reservation is not None and not reservation.reserve(case.case_id):
            # A refusal means the ledger cannot cover the next call, so no later case can be
            # admitted either and every remaining case is recorded, never silently dropped.
            stopped = True
            rows.append(_budget_row(request, case, profile=profile))
            continue
        usage_known = False
        try:
            outcome = _run_case(
                request,
                case,
                evaluations_root=evaluations_root,
                clock=clock,
                gateway=gateway,
                profile=profile,
            )
        except BudgetFailure:
            # The adapter's own ledger check refused the call the run was about to make.
            stopped = True
            rows.append(_budget_row(request, case, profile=profile))
        else:
            rows.append(outcome.row)
            calls += outcome.admitted_calls
            spent_micros += outcome.spent_micros
            usage_known = outcome.usage_known
        if reservation is not None:
            # Settled even when the attempt raised: a possibly billed call settles as unknown.
            reservation.settle(case.case_id, usage_known=usage_known)
    return BenchmarkRun(
        document=report_document(rows),
        rows=tuple(rows),
        exit_code=EXIT_OK,
        admitted_calls=calls,
        spent_micros=spent_micros,
    )


def comparison_document(assessment: PromotionAssessment) -> JsonObject:
    """Render one promotion assessment as the closed, canonical comparison document.

    Args:
        assessment: Scored comparison `roleward.dev.inference_report.assess_promotion` produced.

    Returns:
        A mapping with the eight closed keys, sorted, holding both eligibility flags, the closed
        reasons, both arms' facts, the pairing, the required completed-sample floor and the cost
        cap. Every value is an identifier, a count, a closed label, an integer or `None`, so no
        prompt, excerpt, URL, credential or reasoning text has a slot to occupy.
    """
    return {
        "baseline": assessment.baseline.to_dict(),
        "compact_eligible": assessment.compact_eligible,
        "cost_cap_micros_per_completion": assessment.cost_cap_micros_per_completion,
        "eligible": assessment.eligible,
        "paired": assessment.paired.to_dict(),
        "reasons": [reason.value for reason in assessment.reasons],
        "required_completed_samples": assessment.required_completed_samples,
        "variant": assessment.variant.to_dict(),
    }


def learning_evidence_document(run: BenchmarkRun, comparison: LearningComparison) -> JsonObject:
    """Join one learning run's rows to the composed comparison as one closed document.

    The learning scenario reports one row per case and the comparison reports the observations the
    same cases substantiate, so a receipt is only honest when the two name the same cases. This
    function is additive: it adds no CLI flag, changes no row shape and changes no exit code.

    Args:
        run: Completed learning run whose rows name the cases the receipt may speak about.
        comparison: Comparison composed from the same registry cases; expected to come from
            `roleward.dev.inference_learning.compose_learning_comparison`.

    Returns:
        A mapping with `case_count`, the run's canonical `report` and the comparison's closed
        `comparison` document. Every value is an identifier, a count, a closed label or `None`, so
        no prompt, excerpt, URL, credential or learner datum has a slot to occupy.

    Raises:
        ValueError: If the rows and the comparison name different cases, which would let a receipt
            claim evidence its run did not produce.
    """
    # Imported here because the composition module refers back to this module's `LearningReplay`
    # label model; a module-level import either way would be a cycle.
    from roleward.dev.inference_learning import learning_comparison_document

    row_case_ids = {row.case_id for row in run.rows}
    if row_case_ids != set(comparison.case_ids):
        raise ValueError("a learning receipt joins the rows and the comparison of the same cases")
    return {
        "case_count": len(comparison.case_ids),
        "comparison": learning_comparison_document(comparison),
        "report": dict(run.document),
    }


def _report_refusal(path: Path) -> str | None:
    """Report why one report path may not be written, if it may not.

    Args:
        path: Destination the caller named.

    Returns:
        A redacted reason, or `None` when the path is a new file in an existing directory outside
        `.git` and every test fixture. The reason names the rule, never the path.
    """
    resolved = path.resolve()
    if resolved.is_dir():
        return "the report path is an existing directory"
    if any(part in FORBIDDEN_REPORT_DIRECTORIES for part in resolved.parts):
        return "the report path is inside .git or a test fixture"
    if not resolved.parent.is_dir():
        return "the report path's directory does not exist"
    return None


def _write_report(path: Path, document: Mapping[str, object]) -> None:
    """Write one canonical document atomically, and nothing else.

    Args:
        path: Destination the caller named; already checked by `_report_refusal`.
        document: Canonical report document to serialise.

    Returns:
        Nothing. The document is written to a temporary file in the destination's own directory and
        renamed over it, so a reader never sees a half-written report and no stray file remains.

    Raises:
        OSError: If the temporary file cannot be written or renamed; the temporary file is removed
            before the error propagates.
    """
    payload = json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


def _refusal(request: BenchmarkRequest) -> str | None:
    """Report why one request may not run, if it may not.

    Args:
        request: Request the command built from its arguments.

    Returns:
        A redacted reason, or `None` when the request may run. A live request needs the explicit
        approval flag, both positive ceilings and, for an explicit policy, a reasoning profile the
        provider documents and verifies. Everything is checked before a gateway exists, so an
        unapproved, unbounded or unsupported live run can make no call at all.
    """
    if request.mode is Mode.SCRIPTED:
        return None
    if not request.live_approved:
        return "live mode needs --i-approve-live-spend; nothing was measured and no call was made"
    if request.max_calls is None or request.max_calls < 1:
        return "live mode needs a positive --max-calls ceiling; nothing was measured"
    if request.max_spend_micros is None or request.max_spend_micros < 1:
        return "live mode needs a positive --max-spend-micros ceiling; nothing was measured"
    if request.max_elapsed_ms is not None and request.max_elapsed_ms < 1:
        return "live mode needs a positive --max-elapsed-ms ceiling; nothing was measured"
    profile = _run_profile(request)
    if request.reasoning_effort != "default" and not profile.supported:
        return (
            "live mode needs a reasoning profile the provider documents and verifies; the pinned "
            "model publishes no support for that policy, so nothing was measured and no call was "
            "made"
        )
    return None


def _gateway_for(request: BenchmarkRequest, cases_root: Path) -> ModelGateway:
    """Build the gateway one request runs through.

    Args:
        request: Request the command built from its arguments.
        cases_root: Directory holding the inference registries.

    Returns:
        The scripted replay gateway for an offline run, or a live gateway built from the server's
        live settings for an approved live run.

    Raises:
        BenchmarkRefusal: If a live run's settings are not in live mode with a credential, or the
            live gateway cannot be built. The message names no credential or endpoint. This base
            always refuses: the benchmark replays a reviewed label document and owns no
            provider-bound task asset, and the merged `LiveGateway` stream seam carries no
            reasoning member, so a `low` request could not honestly be measured yet.
    """
    if request.mode is Mode.SCRIPTED:
        return ReplayGateway(load_cases(cases_root, request.scenario))
    raise BenchmarkRefusal(
        "an approved live run is not wired at this base; the offline replay is the measured path"
    )


def _summary(request: BenchmarkRequest, run: BenchmarkRun) -> dict[str, object]:
    """Build the one machine-readable summary line the command prints.

    Args:
        request: Request the run executed.
        run: Completed run.

    Returns:
        Counts, the arm's closed labels, the reasoning policy and its published support, the calls
        and spend the run admitted, the 95th-percentile withholding reasons and the report path. It
        carries no row body, no case input and no recorded answer.
    """
    arms = summarise(run.rows)
    completed = sum(1 for row in run.rows if row.outcome == COMPLETE)
    profile = _run_profile(request)
    return {
        "admitted_calls": run.admitted_calls,
        "cases": len({row.case_id for row in run.rows}),
        "completed": completed,
        "failed": len(run.rows) - completed,
        "mode": request.mode.value,
        "p95_reasons": sorted({arm.p95_reason for arm in arms if arm.p95_reason is not None}),
        "probe_mode": _probe_state(request, profile),
        "reasoning_effort": request.reasoning_effort,
        "reasoning_support": profile.supported,
        "report": None if request.report_path is None else str(request.report_path),
        "rows": len(run.rows),
        "scenario": request.scenario.value,
        "scripted": request.mode is Mode.SCRIPTED,
        "spent_micros": run.spent_micros,
        "transport": request.transport.value,
        "unmeasured": sum(1 for row in run.rows if row.live_disposition != MEASURED),
        "variant": request.variant.value,
    }


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Register the benchmark's options on one argparse parser.

    Args:
        parser: The `benchmark-inference` parser, either the developer CLI's subparser or this
            module's own. Registering them through one function is what keeps the two help texts
            and the accepted options from drifting apart.
    """
    parser.add_argument(
        "--scenario",
        choices=[scenario.value for scenario in Scenario],
        default=Scenario.ANALYSIS.value,
        help="labelled case family to run; defaults to analysis",
    )
    parser.add_argument(
        "--mode",
        choices=[mode.value for mode in Mode],
        default=Mode.SCRIPTED.value,
        help=(
            "scripted replays the recorded answers offline and reports every row unmeasured; live "
            "needs --i-approve-live-spend and both ceilings, and an approved live run is refused "
            "at this base because the benchmark owns no provider-bound task asset"
        ),
    )
    parser.add_argument(
        "--variant",
        choices=[variant.value for variant in Variant],
        default=Variant.BASELINE.value,
        help=(
            "arm to run; baseline is the buffered default, streaming is the diagnostic transport, "
            "and two_way records variant_unavailable until the split strategy is merged"
        ),
    )
    parser.add_argument(
        "--transport",
        choices=[transport.value for transport in Transport],
        default=Transport.BUFFERED.value,
        help="transport the single-task arm uses; diagnostic records a scripted first delta",
    )
    parser.add_argument(
        "--reasoning-effort",
        choices=["default", "low"],
        default="default",
        help=(
            "reasoning policy the run compares; default omits the provider member, and low sends "
            "it only from a profile the provider documents and verifies"
        ),
    )
    parser.add_argument(
        "--report",
        metavar="PATH",
        type=Path,
        default=None,
        help=(
            "file to write the canonical report document to; without it nothing is written and "
            "the command prints counts only. A path inside .git or a fixture, or an existing "
            "directory, is refused"
        ),
    )
    parser.add_argument(
        "--max-calls",
        metavar="N",
        type=int,
        default=None,
        help="gateway calls a live run may make; required and positive for --mode live",
    )
    parser.add_argument(
        "--max-spend-micros",
        metavar="N",
        type=int,
        default=None,
        help="integer micro-USD a live run may spend; required and positive for --mode live",
    )
    parser.add_argument(
        "--max-elapsed-ms",
        metavar="N",
        type=int,
        default=None,
        help=(
            "wall-clock milliseconds a live run may take; unset means the call and spend "
            "ceilings bound the run"
        ),
    )
    parser.add_argument(
        "--i-approve-live-spend",
        action="store_true",
        help="explicitly approve spending on the configured provider; live mode refuses without it",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build this module's own parser, so `main` can run standalone.

    Returns:
        Parser carrying the same options the developer CLI's subcommand registers, with this
        command's program name.
    """
    parser = argparse.ArgumentParser(
        prog="roleward.dev benchmark-inference",
        description=(
            "Run one inference arm over the labelled cases and emit the report contract's rows. "
            "Offline by default: every scripted row is synthetic and unmeasured."
        ),
    )
    add_arguments(parser)
    return parser


def _request_from(arguments: argparse.Namespace) -> BenchmarkRequest:
    """Build one request from a parsed argument namespace.

    Args:
        arguments: Namespace the parser produced from the command's options.

    Returns:
        The request the runner executes.
    """
    return BenchmarkRequest(
        scenario=Scenario(cast("str", arguments.scenario)),
        mode=Mode(cast("str", arguments.mode)),
        variant=Variant(cast("str", arguments.variant)),
        transport=Transport(cast("str", arguments.transport)),
        report_path=cast("Path | None", arguments.report),
        max_calls=cast("int | None", arguments.max_calls),
        max_spend_micros=cast("int | None", arguments.max_spend_micros),
        live_approved=bool(arguments.i_approve_live_spend),
        reasoning_effort=cast("ReasoningEffort", arguments.reasoning_effort),
        # A live reservation surface is injected by a caller that owns the ledger; the command
        # itself never writes a spend record, so no port is built from the command line.
        budget=None,
        max_elapsed_ms=cast("int | None", arguments.max_elapsed_ms),
    )


def main(argv: Sequence[str]) -> int:
    """Run one benchmark command and return its process exit code.

    Args:
        argv: Arguments after the `benchmark-inference` command name.

    Returns:
        `0` when the run produced its rows, including rows whose validation failed, and
        `EXIT_REFUSED` when the command refused to run or could not read its inputs. Argparse exits
        with its own status for an invalid command line, and `--help` exits `0`.
    """
    request = _request_from(build_parser().parse_args(list(argv)))
    refusal = _refusal(request)
    if refusal is None and request.report_path is not None:
        refusal = _report_refusal(request.report_path)
    if refusal is not None:
        print(f"benchmark-inference refused: {refusal}", file=sys.stderr)
        return EXIT_REFUSED
    try:
        gateway = _gateway_for(request, DEFAULT_CASES_ROOT)
        run = run_benchmark(
            request,
            cases_root=DEFAULT_CASES_ROOT,
            clock=ScriptedClock() if request.mode is Mode.SCRIPTED else time.monotonic_ns,
            gateway=gateway,
        )
        if request.report_path is not None:
            _write_report(request.report_path, run.document)
    except BenchmarkRefusal as refused:
        print(f"benchmark-inference refused: {refused.message}", file=sys.stderr)
        return EXIT_REFUSED
    except OSError:
        print(
            "benchmark-inference refused: the report could not be written; nothing was published",
            file=sys.stderr,
        )
        return EXIT_REFUSED
    print(json.dumps(_summary(request, run), sort_keys=True))
    return run.exit_code
