"""B5.12: one bounded live grounding journey — a search, an extraction and a cited answer.

Every other grounding test in this repository is offline: a fixture corpus, a scripted model and
recorded answers. The E0 report still has to say whether the *real* path works — a search provider
returning public pages, an extraction that keeps provenance, and one answer whose claims cite the
passages it retrieved — and that cannot be claimed from fixtures. This module is the one opt-in run
that measures it, and the receipt it writes is the evidence.

One journey, and every bound that keeps it one
----------------------------------------------
The run is a single linear sequence, and each step is bounded before it starts:

* **A goal with a missing facet.** The goal names an essential target of the committed knowledge
  seed, `skill:background-job-processing`. No source in the i2-i4 corpus states that skill's label,
  so the preparation has a reason to research rather than a permission to. The run proves that
  premise before it starts instead of assuming it.
* **One search.** `prepare_source_pack` runs in `live` mode under a one-query, one-topic,
  one-source `ResearchBudget`. A recording search adapter counts the calls, so "one search" is a
  measured fact, and keeps the query text, the hit count and every provider limit.
* **One extraction.** The same budget caps fetched sources at one, and a recording extractor counts
  the fetches. Passages are counted from the derived index; the page text never leaves the process.
* **One answer.** One tutor turn grounded on the prepared pack, called with `max_repairs=0`, so
  exactly one generation call is possible. Its citations are counted and each one's structural
  outcome is read from the committed turn; the answer text never leaves the process.
* **One model step.** The Deploy adapter probes its backend before its first generation, so the run
  prices a worst-case envelope of that probe plus this turn. When the shared ledger cannot cover the
  envelope the run records `skipped` with the reason and still passes.

A timeout, a rate limit, a ledger refusal or a refused fetch is recorded as a partial and never
fails the lane: a limited outcome that is written down *is* the evidence this card exists to
produce. Only a crash, or a receipt that leaks content, fails.

The tutor output ceiling is raised here, and that is a recorded partial
----------------------------------------------------------------------
`TUTOR_GENERATION_LIMITS` bounds one turn at 1,500 output tokens. The pinned model spends most of
its completion budget on reasoning, and this run measured the consequence: at a 1,500-token ceiling
the provider answered `finish_reason: length` with empty visible content, which the adapter reports
as a `malformed_response` provider failure. This harness therefore calls the turn with Deploy's
documented 65,536-token ceiling and no repair, records the figure, and keeps the truncation as the
named partial it is (F-LIVE-02, the same class the planner and lesson prompts hit). The runtime's
own default is untouched: `tutor_turn` takes its limits from its caller, and this module is a
caller.

What the receipt may contain, and what it may not
-------------------------------------------------
The receipt is one JSON document plus a generated Markdown summary. Both carry closed codes, integer
counts, integer micro-USD, identifiers, public locators and the reviewed rights and licence labels;
neither carries a key, a key fragment, a length of one, a bearer header value, a prompt, a source
page or an answer. `SuppressedContent` keeps the run's own texts in memory only, so the module's
sanitiser test can prove they are absent from both documents without any of them being written,
printed or logged.

The balance is one owner's, and the receipt says so
---------------------------------------------------
`spend_ledger` rows are scoped per owner while the $30 cap is the owner's, so the two readings this
receipt publishes are the balance of this run's own owner — the recorded opening charge of 433
micro-USD plus whatever this run spent — and not a sum over every developer owner the milestone has
used. The README line and the readable summary both name that scope, so a reader cannot mistake
29,999,567 remaining for the milestone's whole remainder.

One run is not a benchmark
--------------------------
This is a single journey over one facet, one page and one answer. It says the path works once, and
nothing about how often it works, whether it generalises, or how it behaves under load. The receipt
states that in its own `sample` block, in the same words the readable document prints, so no reader
can mistake one observation for a rate.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Final, cast
from uuid import uuid7

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, case, func, insert, select

from roleward.adapters.extract.html import SafeHtmlExtractor
from roleward.adapters.llm.live import LiveGateway, LiveProviderError, ProviderUsage
from roleward.adapters.persistence.lessons import SqliteLessonStore
from roleward.adapters.persistence.notebook import SqliteNotebookLibrary
from roleward.adapters.persistence.passages import SqlitePassageIndex
from roleward.adapters.persistence.sessions import SqliteSessionStore
from roleward.adapters.persistence.spend import SqliteSpendLedger, ensure_ledger_run
from roleward.adapters.persistence.sqlite.engine import (
    connection_scope,
    create_sqlite_engine,
    database_path_from_env,
)
from roleward.adapters.persistence.sqlite.metadata import (
    JOURNEYS,
    OWNERS,
    PASSAGES,
    SPEND_LEDGER,
)
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.adapters.search import build_search_provider
from roleward.adapters.search.rights import provider_rights
from roleward.api.settings import SEARCH_API_KEY_NAMES
from roleward.dev import fixtures
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.evidence import AssistanceLevel
from roleward.engine.contracts.live import MICRO_USD_PER_USD, SpendBasis, SpendRecord
from roleward.engine.contracts.notebook import (
    CitationValidationState,
    Lesson,
    LessonSourcePack,
    LessonSourcePackStatus,
    ResearchBudget,
    SourcePackRef,
    StudySession,
    StudySessionStatus,
    TutorTurn,
)
from roleward.engine.contracts.planning import Activity, LearningObjective, Rubric, RubricCriterion
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import normalise_source_text
from roleward.engine.ports.extract import (
    ContentExtractor,
    ExtractedSource,
    ExtractionError,
    ExtractionRequest,
)
from roleward.engine.ports.model_gateway import (
    Capabilities,
    GenerationLimits,
    ModelGateway,
    ModelResult,
    TutorStream,
)
from roleward.engine.ports.search import (
    PublicSearchQuery,
    SearchOutcome,
    SearchProvider,
    SearchProviderName,
)
from roleward.engine.ports.store import CapturedSourceRecord
from roleward.engine.runtime.errors import RolewardError
from roleward.engine.runtime.knowledge_seed import load_committed_seed
from roleward.engine.runtime.lesson import LessonCommit
from roleward.engine.runtime.live_budget import (
    CallCeiling,
    LedgerAccount,
    LiveBudgetGuard,
    price_micro_usd,
    utc_now,
)
from roleward.engine.runtime.notebook import (
    LivePackResearch,
    PackPreparationRequest,
    PackSearchMode,
    SourcePackPreparation,
    prepare_source_pack,
)
from roleward.engine.runtime.operation_registry import TutorTurnPayload
from roleward.engine.runtime.session import SessionCommit
from roleward.engine.runtime.tutor import (
    TUTOR_GENERATION_LIMITS,
    TutorMemory,
    TutorTurnCommitted,
    TutorTurnEvent,
    tutor_turn,
)

#: Marker so the module is opt-in: the default suite deselects every test here.
pytestmark = pytest.mark.live

#: Environment variable an operator exports to let a live run reach a provider (`conftest`).
ALLOW_NETWORK_ENV: Final[str] = "ROLEWARD_ALLOW_NETWORK"

#: Environment variable naming the JSON receipt this run writes; the committed path is the default.
REPORT_PATH_ENV: Final[str] = "ROLEWARD_LIVE_GROUNDING_REPORT"

#: Endpoint and model facts the live adapter reads; the harness never invents either.
ENDPOINT_ENV: Final[str] = "ROLEWARD_LLM_BASE_URL"
MODEL_ENV: Final[str] = "ROLEWARD_LLM_MODEL"

#: Credential variables, in the order the documented live run accepts them.
CREDENTIAL_ENV: Final[str] = "ROLEWARD_LLM_API_KEY"
OWNER_CREDENTIAL_ENV: Final[str] = "DEPLOY_API_KEY"

#: Search family setting this run reads, so its receipt can name what was configured.
SEARCH_FAMILY_ENV: Final[str] = "ROLEWARD_SEARCH_PROVIDER"

#: Versioned name of the receipt document this module writes.
RECEIPT_SCHEMA: Final[str] = "live-grounding-receipt/v1"

#: Path of the JSON receipt inside the evidence pack, relative to the repository root.
RECEIPT_RELATIVE_PATH: Final[str] = "docs/evidence/i5/cp14/live-grounding.json"

#: Path of the readable summary beside it.
SUMMARY_RELATIVE_PATH: Final[str] = "docs/evidence/i5/cp14/live-grounding.md"

#: Frozen corpus whose sources seed the library, so the gap is measured against real pages.
SCENARIO_ID: Final[str] = "i2-i4"

#: The reviewed seed skill the goal is derived from: an essential gap the corpus does not cover.
GOAL_SKILL: Final[str] = "skill:background-job-processing"

#: The objective's observable action and evidence criterion: public curriculum text only.
OBJECTIVE_ACTION: Final[str] = "Retry a background job whose worker process crashed."
EVIDENCE_CRITERION: Final[str] = (
    "Explains how a background job is retried when the worker process crashes"
)

#: The one learner message this turn sends. It names no person, employer or advert.
#:
#: The turn is grounded on the passages the one search actually produced, so the question names what
#: that page covers: a job execution and what it records while it runs. The goal's facet is the
#: missing skill the search was made for, and the retrieved page is the nearest public documentation
#: the free family returned for it, which is the honest shape of a live grounding run rather than a
#: corpus written for the question.
LEARNER_MESSAGE: Final[str] = "What does a job execution do while the job runs?"

#: Synthetic principal. One owner is all this run needs; the journey is minted per run.
OWNER: Final[str] = "owner-live-grounding"

#: The journey a ledger row is scoped to: none.
#:
#: `spend_ledger` rows are owner-scoped, and a developer command's spend anchors to its owner
#: exactly as `roleward.dev.live`'s does. Recording this run's cost therefore writes no synthetic
#: journey into the milestone's shared file, while the cost itself is charged where the cap counts.
LEDGER_SCOPE_JOURNEY: Final[None] = None

#: Operation name recorded on the ledger run row. A developer-style run, not a catalogue operation.
OPERATION: Final[str] = "live_grounding"

#: Display metadata the activity carries; none of it is learner content.
ACTIVITY_TITLE: Final[str] = "Live grounding activity"
ACTIVITY_DELIVERABLE: Final[str] = "A written explanation of the retried background job."
ACTIVITY_RATIONALE: Final[str] = (
    "The reviewed seed skill is required by the goal and the committed corpus omits it."
)
ACTIVITY_MINUTES: Final[int] = 90
RUBRIC_VERSION: Final[str] = "1"
DOMAIN_HINTS: Final[tuple[str, ...]] = ("backend",)

#: The lesson body the turn is grounded from. Synthetic curriculum text, written by this module.
LESSON_BODY: Final[str] = (
    "## Retrying a background job\n\n"
    "A retried job must not repeat a completed effect; it resumes from what the worker recorded."
)

#: Calibration instant for every stored row, so the run reads no wall clock but its own end.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)

#: The owner's hard live-model cap in integer micro-USD (D-20; ADR-013). It is not a setting.
LEDGER_CAP_MICRO_USD: Final[int] = 30 * MICRO_USD_PER_USD

#: Calls the Deploy capability probe may make before its first generation (LIVE.01 measured six).
PROBE_CALLS: Final[int] = 6

#: The one cited answer's output ceiling, in tokens: Deploy's documented completion maximum.
#:
#: The runtime's own tutor ceiling is 1,500 tokens, and the pinned model spends most of its
#: completion budget on reasoning: at 1,500 the provider answered `finish_reason: length` with empty
#: visible content, which the adapter reports as a malformed response. This harness raises the
#: ceiling for its one answer, records the figure and keeps the truncation as a named partial.
#: Nothing about the runtime default changes; `tutor_turn` takes its limits from its caller.
TUTOR_OUTPUT_TOKENS: Final[int] = 65_536

#: Generation limits the one turn is called with: no repair, so exactly one model call is possible.
GROUNDING_LIMITS: Final[GenerationLimits] = GenerationLimits(
    max_output_tokens=TUTOR_OUTPUT_TOKENS,
    max_context_tokens=TUTOR_GENERATION_LIMITS.max_context_tokens,
    max_repairs=0,
)

#: Timeout of the one search request and the one fetch, in whole seconds.
SEARCH_TIMEOUT_SECONDS: Final[int] = 30

#: Timeout of the model request owning the one answer, in whole seconds.
#:
#: A search request answers in a second or two, while a 65,536-token completion on this pinned model
#: spends minutes on reasoning before it emits visible content: measured on this run, the default
#: 60-second provider timeout expired before the answer arrived, and the receipt recorded
#: `PROVIDER_UNAVAILABLE`. The envelope the ledger reserves is unaffected — it is priced in tokens,
#: not seconds — so raising the timeout makes the bounded call finish rather than raises its spend.
LLM_TIMEOUT_SECONDS: Final[int] = 300

#: Most extracted bytes the one page may occupy; the port's D-24 per-source ceiling.
MAX_SOURCE_BYTES: Final[int] = 2 * 1024 * 1024

#: Transient retries the one fetch may make. Zero, because the run is one shot.
FETCH_RETRIES: Final[int] = 0

#: Most results the one query may keep, which is the port's per-query ceiling.
RESULTS_PER_QUERY: Final[int] = 10

#: The whole run's conservative envelope: the probe's calls plus the one generation.
MODEL_CEILING: Final[CallCeiling] = CallCeiling(
    context_tokens=GROUNDING_LIMITS.max_context_tokens,
    output_tokens=GROUNDING_LIMITS.max_output_tokens,
    calls=PROBE_CALLS + 1,
)

#: Balance the ledger must hold before the model step runs, in integer micro-USD.
MODEL_FLOOR_MICRO_USD: Final[int] = MODEL_CEILING.estimate_micro_usd

#: Longest run of characters a document may share with a suppressed text before it is a leak.
#:
#: It is generous rather than tight because the run's own documents legitimately repeat public
#: locators, snapshot identifiers and the lesson's heading, and every one of those also appears
#: inside the rendered prompt or the fetched page. A copied passage, an answer sentence or a
#: prompt block is hundreds of characters, so a window this long catches a copy without flagging a
#: shared identifier.
CONTENT_RUN_CHARS: Final[int] = 160

#: Shortest run of credential-alphabet characters that a document may not contain.
#:
#: A provider key, a bearer token and a search subscription token are all long unbroken runs of
#: letters, digits, hyphens and underscores; no locator, snapshot identifier, licence label or
#: schema name in a receipt is 32 characters of that alphabet without a slash, colon or space.
CREDENTIAL_RUN_CHARS: Final[int] = 32

#: One unbroken run of credential-alphabet characters, the shape a key or a token takes.
_RUN_PATTERN: Final[re.Pattern[str]] = re.compile(rf"[A-Za-z0-9._-]{{{CREDENTIAL_RUN_CHARS},}}")

#: Statement the receipt and the readable summary both carry, so neither can overclaim the sample.
SAMPLE_STATEMENT: Final[str] = (
    "This is one journey, not a benchmark. It shows that the live path ran once — one facet, one "
    "search, one fetched page, one cited answer — and nothing about how often it runs, whether it "
    "generalises to other facets or providers, or how it behaves under load."
)

#: Header text a document must not contain: an authentication scheme, or a credential assignment.
FORBIDDEN_MARKERS: Final[tuple[str, ...]] = (
    "Bearer ",
    "Authorization",
    "authorization",
    "DEPLOY_API_KEY=",
    "ROLEWARD_LLM_API_KEY=",
    "ROLEWARD_SEARCH_API_KEY=",
    "BRAVE_API_KEY=",
)


class Stage(StrEnum):
    """The bounded steps of this run, in the order the receipt lists them.

    Each member is one decision a reader checks. A stage that did not run is `skipped` with a
    reason, a stage that ran incompletely is `partial` with a cause, and a stage that completed is
    `ok`.
    """

    GOAL = "goal"
    SEARCH = "search"
    EXTRACTION = "extraction"
    ANSWER = "answer"
    MODEL_SMOKE = "model_smoke"


class Outcome(StrEnum):
    """Closed state of one stage: it ran as documented, it ran partially, or it did not run.

    Attributes:
        OK: The stage produced the result its contract documents.
        PARTIAL: The stage ran and recorded a limitation, which the receipt names.
        SKIPPED: The stage did not run, and the receipt states why.
    """

    OK = "ok"
    PARTIAL = "partial"
    SKIPPED = "skipped"


class ProviderFamily(StrEnum):
    """Closed vocabulary of the search family a run actually used.

    Attributes:
        BRAVE: The optional keyed provider answered the query itself.
        FREE: The keyless composite of Microsoft Learn, MDN, Wikipedia and Stack Exchange.
    """

    BRAVE = "brave"
    FREE = "free"


@dataclass(frozen=True, slots=True)
class Gate:
    """Whether this module may run live, and the documented reason it may not.

    It is a value rather than a `pytest.skip` call so the reason is one string a reader can check,
    and so a run that lacks one environment fact refuses for that fact rather than for a guess.

    Attributes:
        allowed: True only when the operator opted in, a credential exists and both endpoint facts
            are configured.
        reason: The documented skip reason when `allowed` is false; empty when it is true.
    """

    allowed: bool
    reason: str


@dataclass(frozen=True, slots=True)
class SuppressedContent:
    """The text this run produced, held in memory only.

    Nothing here is written, printed, logged or reported. The sanitiser test reads these strings
    only to search the two written documents for them, which is the one use that makes their absence
    provable rather than promised.

    Attributes:
        prompt: The rendered tutor context the model answered.
        answer: The committed answer text.
        page: The extracted page text.
    """

    prompt: str
    answer: str
    page: str


@dataclass(frozen=True, slots=True)
class SourceRecord:
    """One source the preparation evaluated, as much of it as a receipt may carry.

    Attributes:
        snapshot_id: `source:<uuid7>` identifier the snapshot was captured under.
        locator: Canonical public locator the snapshot was read from, or its private fixture path.
        publisher: Publisher name the extraction or fixture recorded, or `None`.
        provenance: `live` when this run discovered and fetched the source, `library` otherwise.
        reuse_policy: The snapshot's reuse policy as its closed wire value.
        rights_status: The reviewed rights status of the provider that found it, or `None` for a
            source this run did not discover.
        licence: The reviewed licence identifier of that provider, or `None`.
        selected: True when the prepared pack selected the snapshot.
    """

    snapshot_id: str
    locator: str
    publisher: str | None
    provenance: str
    reuse_policy: str
    rights_status: str | None
    licence: str | None
    selected: bool

    def as_document(self) -> dict[str, object]:
        """Render this source as one element of the receipt's `sources` array.

        Returns:
            The identity, the locator and the closed rights and provenance labels. No page text and
            no excerpt is reachable from here.
        """
        return {
            "licence": self.licence,
            "locator": self.locator,
            "provenance": self.provenance,
            "publisher": self.publisher,
            "reuse_policy": self.reuse_policy,
            "rights_status": self.rights_status,
            "selected": self.selected,
            "snapshot_id": self.snapshot_id,
        }


@dataclass(frozen=True, slots=True)
class SearchRecord:
    """What the one search call did, in counts and closed labels.

    Attributes:
        query: The public query text the run sent. It is the derived facet label, which is public
            curriculum text and never a CV line, an employer or a note.
        calls: Queries the family was asked, which must be exactly one.
        results: Hits the family returned for that query, before the fetch cap.
        provider_limits: One closed `provider:reason` label per provider that returned nothing
            usable, so a partial search is visible rather than inferred.
        duplicates: Pages several providers returned, which the composite deduplicated.
        dropped_results: Hits removed by the per-query cap.
    """

    query: str
    calls: int
    results: int
    provider_limits: tuple[str, ...]
    duplicates: int
    dropped_results: int

    def as_document(self) -> dict[str, object]:
        """Render the one search as the receipt's `search` object.

        Returns:
            The query text, the call and hit counts, the provider limits, duplicates and drops.
        """
        return {
            "calls": self.calls,
            "dropped_results": self.dropped_results,
            "duplicates": self.duplicates,
            "provider_limits": list(self.provider_limits),
            "query": self.query,
            "results": self.results,
        }


@dataclass(frozen=True, slots=True)
class ExtractionRecord:
    """What the one extraction did, in counts, without any of the page.

    Attributes:
        requested: Fetches the research adapter attempted.
        extracted: Fetches that produced a pinned source.
        refused: One `host:reason` label per refused fetch.
        snapshot_id: The snapshot the one extraction produced, or `None` when it produced none.
        passages: Passages the derived index holds for that snapshot.
        mode: The extraction mode the adapter reported, or `None`.
        reuse_policy: The reuse state the source was captured under, or `None`.
        spans_complete: True when every paragraph of the page became a span.
    """

    requested: int
    extracted: int
    refused: tuple[str, ...]
    snapshot_id: str | None
    passages: int
    mode: str | None
    reuse_policy: str | None
    spans_complete: bool | None

    def as_document(self) -> dict[str, object]:
        """Render the one extraction as the receipt's `extraction` object.

        Returns:
            Fetch and passage counts, the snapshot identity, the extraction mode and reuse state.
        """
        return {
            "extracted": self.extracted,
            "mode": self.mode,
            "passages": self.passages,
            "refused": list(self.refused),
            "requested": self.requested,
            "reuse_policy": self.reuse_policy,
            "snapshot_id": self.snapshot_id,
            "spans_complete": self.spans_complete,
        }


@dataclass(frozen=True, slots=True)
class AnswerRecord:
    """What the one cited answer did, in counts and closed validation states.

    Attributes:
        committed: True when the turn reached its validated terminal event.
        citations: Citations the committed turn carries.
        resolved: Citations whose structural validation outcome is `validated`.
        unresolved: Citations that were committed `unsupported` or `unavailable`.
        repair_used: True when the turn spent a citation repair, which this run's limits disallow.
        manifest_passages: Passages the turn's retrieval manifest offered.
        error_code: Closed code of the provider or engine failure that stopped the turn, or `None`.
        finish_reason: The provider's closed stop reason when a failure reported one, else `None`.
    """

    committed: bool
    citations: int
    resolved: int
    unresolved: int
    repair_used: bool
    manifest_passages: int
    error_code: ErrorCode | None = None
    finish_reason: str | None = None

    def as_document(self) -> dict[str, object]:
        """Render the one answer as the receipt's `answer` object.

        Returns:
            Citation counts, the manifest size, whether a repair ran and the closed failure code.
        """
        return {
            "citations": self.citations,
            "committed": self.committed,
            "error_code": None if self.error_code is None else self.error_code.value,
            "finish_reason": self.finish_reason,
            "manifest_passages": self.manifest_passages,
            "repair_used": self.repair_used,
            "resolved": self.resolved,
            "unresolved": self.unresolved,
        }


@dataclass(frozen=True, slots=True)
class ModelRecord:
    """The ledger's view of the model step: its tokens, prices and the balance around it.

    Attributes:
        skipped: True when the ledger could not cover the run's envelope, so no call was made.
        skip_reason: Why the step was skipped, or `None` when it ran.
        model: Provider model identifier, for provenance only.
        probe_tokens: `(input, output)` tokens the capability probe's own calls reported.
        answer_tokens: `(input, output)` tokens the one generation reported.
        probe_micro_usd: Price of the probe's tokens at the published rates.
        answer_micro_usd: Price of the generation's tokens at the published rates.
        total_micro_usd: What the two calls cost together.
        ledger_before: The ledger balance read before the reservation was taken.
        ledger_after: The ledger balance read after every call and its spend row.
        records: Ledger rows this run appended.
        findings: Closed probe finding codes, each once; empty for a fully capable backend.
    """

    skipped: bool
    skip_reason: str | None
    model: str
    probe_tokens: tuple[int | None, int | None]
    answer_tokens: tuple[int | None, int | None]
    probe_micro_usd: int
    answer_micro_usd: int
    total_micro_usd: int
    ledger_before: LedgerAccount | None
    ledger_after: LedgerAccount | None
    records: int
    findings: tuple[str, ...] = ()

    def as_document(self) -> dict[str, object]:
        """Render the model step as the receipt's `model` object.

        Returns:
            Integer micro-USD, integer token counts, the ledger readings and closed finding codes.
            No prompt, response, key or provider body is reachable from here.
        """
        return {
            "answer_micro_usd": self.answer_micro_usd,
            "answer_tokens": {"input": self.answer_tokens[0], "output": self.answer_tokens[1]},
            "findings": list(self.findings),
            "ledger_after": None if self.ledger_after is None else self.ledger_after.as_summary(),
            "ledger_before": (
                None if self.ledger_before is None else self.ledger_before.as_summary()
            ),
            "model": self.model,
            "probe_micro_usd": self.probe_micro_usd,
            "probe_tokens": {"input": self.probe_tokens[0], "output": self.probe_tokens[1]},
            "records": self.records,
            "skip_reason": self.skip_reason,
            "skipped": self.skipped,
            "total_micro_usd": self.total_micro_usd,
        }


@dataclass(frozen=True, slots=True)
class StageReceipt:
    """One stage's closed outcome and, when it is not `ok`, the cause.

    Attributes:
        stage: Which stage this receipt describes.
        outcome: One of `Outcome`'s three values.
        cause: Closed code or short safe sentence naming why the stage is partial or skipped.
    """

    stage: Stage
    outcome: Outcome
    cause: str | None = None

    def as_document(self) -> dict[str, object]:
        """Render this stage as one element of the receipt's `stages` array.

        Returns:
            The stage name, its closed outcome and its cause.
        """
        return {"cause": self.cause, "outcome": self.outcome.value, "stage": self.stage.value}


@dataclass(frozen=True, slots=True)
class GroundingReceipt:
    """One live grounding run's whole evidence: its stages, counts, spend and limits.

    Attributes:
        provider_family: The search family that actually answered, never the one configured.
        configured_family: The family the run asked for, so a fallback is visible.
        model: Provider model identifier, for provenance only.
        corpus: Frozen scenario identifier the library was seeded from.
        goal_skill: Reviewed seed skill the goal is derived from.
        facet: The derived facet label the search asked about.
        pack_status: The prepared pack's closed status.
        search: The one search's counts, or `None` when no search ran.
        extraction: The one extraction's counts, or `None` when no extraction ran.
        answer: The one answer's counts, or `None` when no answer ran.
        model_run: The ledger's view of the model step.
        sources: Every source the preparation evaluated.
        stages: One receipt per stage, in `Stage` order.
        limits: The bounds the run was given.
        owners: Every owner's rows in the shared ledger, read after the run, so a reader can add the
            milestone up per owner instead of trusting a single scope.
        generated_at: Instant the document was built; this is the module's only clock read.
    """

    provider_family: ProviderFamily
    configured_family: str
    model: str
    corpus: str
    goal_skill: str
    facet: str
    pack_status: str
    search: SearchRecord | None
    extraction: ExtractionRecord | None
    answer: AnswerRecord | None
    model_run: ModelRecord
    sources: tuple[SourceRecord, ...]
    stages: tuple[StageReceipt, ...]
    limits: Mapping[str, int]
    owners: tuple[OwnerLedger, ...]
    generated_at: datetime

    def as_document(self) -> dict[str, object]:
        """Render the receipt as the one JSON document this card documents.

        Returns:
            The schema, the families, the facet and counts, the ledger readings and the stages.
            Every value is a closed label, an identifier, an integer or a public locator.
        """
        return {
            "answer": None if self.answer is None else self.answer.as_document(),
            "configured_family": self.configured_family,
            "corpus": self.corpus,
            "extraction": None if self.extraction is None else self.extraction.as_document(),
            "facet": self.facet,
            "generated_at": self.generated_at.astimezone(UTC).isoformat(),
            "goal_skill": self.goal_skill,
            "limits": dict(self.limits),
            "model": self.model_run.as_document(),
            "ledger_owners": [owner.as_document() for owner in self.owners],
            "model_id": self.model,
            "pack_status": self.pack_status,
            "provider_family": self.provider_family.value,
            "sample": SAMPLE_STATEMENT,
            "schema": RECEIPT_SCHEMA,
            "search": None if self.search is None else self.search.as_document(),
            "sources": [source.as_document() for source in self.sources],
            "stages": [stage.as_document() for stage in self.stages],
        }

    def partials(self) -> tuple[StageReceipt, ...]:
        """List every stage that is not `ok`.

        Returns:
            The partial and skipped stages, in `Stage` order, so a reader sees every cause at once.
        """
        return tuple(receipt for receipt in self.stages if receipt.outcome is not Outcome.OK)


@dataclass(frozen=True, slots=True)
class GroundingRun:
    """Everything one live grounding run produced, for the receipt and the documents.

    Attributes:
        receipt: The evidence document.
        suppressed: The texts the run produced, held so the sanitiser test can prove their absence.
    """

    receipt: GroundingReceipt
    suppressed: SuppressedContent


def _env(name: str) -> str:
    """Read one environment variable as trimmed text.

    Args:
        name: Variable name to read.

    Returns:
        Its trimmed value, or an empty string when it is unset or blank, so an exported but empty
        variable never counts as a configured fact.
    """
    return os.environ.get(name, "").strip()


def _credential() -> str:
    """Return the provider credential from the documented variables, never printing it.

    Returns:
        The first non-empty value of `ROLEWARD_LLM_API_KEY` or `DEPLOY_API_KEY`, or an empty string.
    """
    return _env(CREDENTIAL_ENV) or _env(OWNER_CREDENTIAL_ENV)


def _search_key() -> SecretStr:
    """Return the optional search credential from the aliases the settings model accepts.

    Returns:
        The `ROLEWARD_SEARCH_API_KEY` value, else the unprefixed `BRAVE_API_KEY` the deployment
        exports, or an empty `SecretStr`. Only the credential's presence is ever reported.
    """
    for name in SEARCH_API_KEY_NAMES:
        value = _env(name)
        if value:
            return SecretStr(value)
    return SecretStr("")


def live_gate() -> Gate:
    """Report whether this process may run the live grounding journey.

    Returns:
        A gate that is allowed only when the operator exported `ROLEWARD_ALLOW_NETWORK=1`, a
        provider credential is present and both endpoint facts are configured. Every refusal names
        the variable it needs and never a value.
    """
    if _env(ALLOW_NETWORK_ENV) != "1":
        return Gate(
            False, f"live grounding needs {ALLOW_NETWORK_ENV}=1; the network guard is active"
        )
    if not _credential():
        return Gate(
            False,
            f"live grounding needs {CREDENTIAL_ENV} or the owner's {OWNER_CREDENTIAL_ENV}; "
            "reads a key from a file",
        )
    missing = [name for name in (ENDPOINT_ENV, MODEL_ENV) if not _env(name)]
    if missing:
        return Gate(
            False,
            f"live grounding needs {', '.join(missing)}; it never invents an endpoint or a model",
        )
    return Gate(True, "")


def repository_root() -> Path:
    """Return the repository root that holds `docs/` and `backend/`.

    Returns:
        The directory three levels above this module, resolved from the file rather than from the
        working directory, so a run started in `backend/` finds the same evidence pack.
    """
    return Path(__file__).resolve().parents[3]


def _seed_scope(engine: Engine) -> Scope:
    """Insert one synthetic owner and one journey and return the scope they authorise.

    Args:
        engine: Engine over the freshly migrated database.

    Returns:
        The journey-scoped `Scope` every read and write of this run takes first.
    """
    journey_id = f"journey:{uuid7()}"
    with engine.begin() as connection:
        connection.execute(insert(OWNERS).values(owner_id=OWNER, created_at=FIXED_TIME.isoformat()))
        connection.execute(
            insert(JOURNEYS).values(
                journey_id=journey_id,
                owner_id=OWNER,
                mode="career_transition",
                status="active",
                title="Synthetic live grounding journey",
                target_date=None,
                hours_per_week=6,
                capacity_minutes=[360, 360],
                updated_at=FIXED_TIME.isoformat(),
                version=1,
            )
        )
    return Scope(owner_id=OWNER, journey_id=journey_id)


def objective() -> LearningObjective:
    """Build the goal whose reviewed seed skill the committed corpus does not cover.

    Returns:
        The objective at version 1, naming the seed skill as its target and one public evidence
        criterion, which is the sentence the pack derives its single facet label from.
    """
    return LearningObjective(
        id="objective:live-grounding",
        target_id=GOAL_SKILL,
        observable_action=OBJECTIVE_ACTION,
        essential=True,
        evidence_criteria=(EVIDENCE_CRITERION,),
        version=1,
    )


def assert_goal_targets_the_corpus_gap() -> None:
    """Prove the goal's skill is a committed seed entry the corpus never states.

    A goal whose skill the corpus already covered would make the preparation reuse a stored pack
    and search nothing, so the card's premise would be silently false. The check is asserted rather
    than assumed.

    Returns:
        None. The assertion is the check.

    Raises:
        AssertionError: If the seed does not carry the skill, or if a corpus source already states
            its label.
    """
    seed = load_committed_seed()
    assert GOAL_SKILL in seed.by_id, "the goal names a committed seed skill"
    label = seed.by_id[GOAL_SKILL].label
    scenario = fixtures.load_scenario(SCENARIO_ID)
    corpus = "\n".join(scenario.sources.values()).casefold()
    assert label.casefold() not in corpus, (
        f"the committed corpus already states {label!r}, so the run would find no missing facet"
    )


def _record_goal(scope: Scope, engine: Engine) -> tuple[Activity, Rubric]:
    """Build and store the objective, activity and frozen rubric the pack and turn pin.

    Args:
        scope: Journey the records belong to.
        engine: Engine whose record store receives the documents.

    Returns:
        The activity and the rubric that judges it, both scoped to the journey.
    """
    goal = objective()
    activity = Activity(
        id=f"activity:{uuid7()}",
        title=ACTIVITY_TITLE,
        activity_type="project",
        objective_ids=(goal.id,),
        minutes=ACTIVITY_MINUTES,
        deliverable=ACTIVITY_DELIVERABLE,
        rationale=ACTIVITY_RATIONALE,
    )
    rubric = Rubric(
        id="rubric:live-grounding",
        activity_id=activity.id,
        version=RUBRIC_VERSION,
        criteria=(
            RubricCriterion(
                id="rubric:live-grounding-criterion",
                statement=EVIDENCE_CRITERION,
                observable_evidence="The explanation names the retry and the recorded outcome.",
                required=True,
                critical=False,
            ),
        ),
    )
    records = SqliteRecordStore(engine)
    records.put(scope, goal.id, goal, created_at=FIXED_TIME, expected_version=None)
    records.put(scope, activity.id, activity, created_at=FIXED_TIME, expected_version=None)
    records.put(scope, rubric.id, rubric, created_at=FIXED_TIME, expected_version=None)
    return activity, rubric


def _seed_library(scope: Scope, engine: Engine) -> None:
    """Capture the committed corpus's sources into the journey's library.

    The corpus is what makes the gap measurable: the preparation assesses coverage against these
    real stored pages first, so the facet enters research unresolved.

    Args:
        scope: Journey the sources belong to.
        engine: Engine whose notebook library receives the captures.
    """
    library = SqliteNotebookLibrary(engine)
    scenario = fixtures.load_scenario(SCENARIO_ID)
    for snapshot in scenario.snapshots:
        text = normalise_source_text(scenario.sources[Path(snapshot.locator).stem])
        library.store_source(
            scope, CapturedSourceRecord(snapshot=snapshot, text=text), created_at=FIXED_TIME
        )
    SqlitePassageIndex(engine, clock=lambda: FIXED_TIME).rebuild(scope)


class RecordingSearch:
    """A live search family that counts its calls and keeps each outcome for the receipt.

    It is the narrowest possible wrapper: the outcome it returns is exactly the adapter's, so the
    measurement never changes the path it measures. Its counters turn "one search" from an intention
    into a fact, and its kept outcomes are where the query text, hit count and limits come from.

    Attributes:
        provider: The real family every call is delegated to.
        calls: Query texts this run sent, in order.
        outcomes: Every outcome the family returned, in the same order.
    """

    def __init__(self, provider: SearchProvider) -> None:
        """Bind the real family and empty the record.

        Args:
            provider: Configured search family the run delegates to.
        """
        self.provider = provider
        self.calls: list[str] = []
        self.outcomes: list[SearchOutcome] = []

    @property
    def name(self) -> SearchProviderName:
        """Return the real family's name, which is what a hit and a limit are attributed to.

        Returns:
            The provider family name.
        """
        return self.provider.name

    def search(self, query: PublicSearchQuery, /) -> SearchOutcome:
        """Send one query, delegate it unchanged and keep the outcome.

        Args:
            query: Validated public query.

        Returns:
            The family's own outcome.
        """
        outcome = self.provider.search(query)
        self.calls.append(query.text)
        self.outcomes.append(outcome)
        return outcome

    def document(self) -> SearchRecord:
        """Summarise the calls into the receipt's search object.

        Returns:
            The query text, the call and hit counts, every provider limit, the duplicates and the
            dropped results, summed across the calls the run made.
        """
        return SearchRecord(
            query="" if not self.calls else self.calls[0],
            calls=len(self.calls),
            results=sum(len(outcome.results) for outcome in self.outcomes),
            provider_limits=tuple(
                f"{limit.provider.value}:{limit.reason.value}"
                for outcome in self.outcomes
                for limit in outcome.limits
            ),
            duplicates=sum(len(outcome.duplicates) for outcome in self.outcomes),
            dropped_results=sum(outcome.dropped_results for outcome in self.outcomes),
        )


class RecordingExtractor:
    """A live extractor that counts its fetches and refuses nothing itself.

    The extractor is the only place a page enters the run, so its counters are the honest measure of
    "one extraction". A refused fetch is counted and labelled with the host and the closed reason:
    that is a partial, never a failure.

    Attributes:
        extractor: The real safe extractor every call is delegated to.
        requested: Locators this run asked to fetch, in order.
        extracted: Fetches that produced a pinned source, in order.
        refused: One `host:reason` label per refused fetch.
    """

    def __init__(self, extractor: ContentExtractor) -> None:
        """Bind the real extractor and empty the record.

        Args:
            extractor: Configured safe extractor the run delegates to.
        """
        self.extractor = extractor
        self.requested: list[str] = []
        self.extracted: list[ExtractedSource] = []
        self.refused: list[str] = []

    def extract(self, request: ExtractionRequest, /) -> ExtractedSource:
        """Fetch one locator and keep or count its result.

        Args:
            request: The approved locator and the snapshot identity the application minted.

        Returns:
            The extractor's own result unchanged.

        Raises:
            ExtractionError: The extractor's own refusal, unchanged; the runtime records it as a
                discovery refusal and this class keeps its label.
        """
        self.requested.append(request.locator)
        try:
            source = self.extractor.extract(request)
        except ExtractionError as error:
            self.refused.append(f"{_host_of(request.locator)}:{error.kind.value}")
            raise
        self.extracted.append(source)
        return source

    def document(self, *, passages: int) -> ExtractionRecord:
        """Summarise the fetches into the receipt's extraction object.

        Args:
            passages: Passages the derived index holds for the one extracted snapshot.

        Returns:
            The fetch and passage counts, the snapshot identity, the mode and the reuse state. No
            page text, excerpt or span is reachable from here.
        """
        source = None if not self.extracted else self.extracted[0]
        return ExtractionRecord(
            requested=len(self.requested),
            extracted=len(self.extracted),
            refused=tuple(self.refused),
            snapshot_id=None if source is None else source.snapshot.id,
            passages=passages,
            mode=None if source is None else source.mode.value,
            reuse_policy=None if source is None else source.reuse.value,
            spans_complete=None if source is None else source.spans_complete,
        )


def _host_of(locator: str) -> str:
    """Return the host of one locator, for a refusal label that names no path or query.

    Args:
        locator: Canonical https locator a fetch was requested for.

    Returns:
        The netloc of the locator. A refusal names the host so two publishers can be told apart, and
        never a path, a query string or a token.
    """
    return locator.split("://", 1)[-1].split("/", 1)[0]


class NoMemory:
    """The scoped learner-memory fake: this run reads no learner memory.

    A tutor turn takes a memory port so it can quote accepted evidence. This run starts a fresh
    journey with no evidence and no observations, so the answer rests only on the passages the pack
    permits — which is exactly what the card asks to measure.
    """

    def relevant_evidence(self, scope: Scope, objective_id: str) -> tuple[object, ...]:
        """Return no evidence, so the turn's context holds nothing from memory.

        Args:
            scope: The journey the caller is authorised for.
            objective_id: The objective the port would filter on.

        Returns:
            The empty tuple.
        """
        return ()

    def relevant_observations(self, scope: Scope, objective_id: str) -> tuple[object, ...]:
        """Return no observations, so the turn's context holds nothing from memory.

        Args:
            scope: The journey the caller is authorised for.
            objective_id: The objective the port would filter on.

        Returns:
            The empty tuple.
        """
        return ()


class UsageRecorder:
    """Route the gateway's usage notifications to the ledger, for the generation only.

    LIVE.01 notifies every completion it parses, the capability probe's included, while the probe
    also returns the aggregate usage of all its calls. Recording both would charge the probe twice,
    so the probe is recorded once from its aggregate and the notifications are ignored until the
    generation starts, exactly as `roleward.dev.live` does.

    Attributes:
        recording: True once the aggregate probe row is written.
    """

    def __init__(self, guard: LiveBudgetGuard) -> None:
        """Bind the recorder to the run's reserved guard.

        Args:
            guard: The guard whose `observe` writes one ledger row per completion.
        """
        self._guard = guard
        self.recording = False

    def __call__(self, usage: ProviderUsage) -> None:
        """Record one completion's usage once the generation has started.

        Args:
            usage: The provider's reported figures for one completion.

        Returns:
            None. Notifications received while the probe measures are ignored on purpose.
        """
        if self.recording:
            self._guard.observe(usage)


class ContextCapturingGateway:
    """A gateway wrapper that keeps the rendered context, so the receipt can prove it is absent.

    Every call is delegated unchanged; the only thing added is a copy of the prompt the turn
    rendered. That copy never leaves memory, and the module's sanitiser test is its only reader.

    Attributes:
        context: The most recent rendered context the turn asked the gateway to answer.
    """

    def __init__(self, gateway: ModelGateway) -> None:
        """Bind the real gateway and clear the copy.

        Args:
            gateway: The gateway every call is delegated to.
        """
        self._gateway = gateway
        self.context = ""

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Delegate one streamed generation and keep its context.

        Args:
            task: Task slug.
            context: Prompt-ready engine context, kept in memory only.
            limits: Generation budget.

        Returns:
            The real gateway's stream, unchanged.
        """
        self.context = context
        return self._gateway.stream(task, context, limits)

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Delegate one non-streamed generation unchanged.

        Args:
            task: Task slug.
            context: Prompt-ready engine context.
            output_schema: Strict output model.
            limits: Generation budget.

        Returns:
            The real gateway's result, unchanged.
        """
        self.context = context
        return self._gateway.generate(task, context, output_schema, limits)

    def capabilities(self) -> Capabilities:
        """Return the real gateway's declared capability record.

        Returns:
            The gateway's capability record.
        """
        return self._gateway.capabilities()


@dataclass(frozen=True, slots=True)
class OwnerLedger:
    """One owner's rows in the shared spend ledger, as the whole-ledger read sees them.

    The `$30` cap is the owner's, and `spend_ledger` rows are scoped per owner, so this run's own
    charge lands under its own scope while the milestone's earlier spend sits under the owners its
    other live cards used. Publishing one row per owner is what lets a reader add the milestone up
    without this run inventing a summed figure whose per-owner unknown charge it cannot know.

    Attributes:
        owner_id: Owner the rows are scoped to. A synthetic developer identifier, never a person.
        records: Ledger rows that owner holds.
        recorded_cost_micro_usd: Sum of the integer costs those rows recorded.
        unknown_calls: Rows whose basis is `unknown`, so a call happened without a figure.
    """

    owner_id: str
    records: int
    recorded_cost_micro_usd: int
    unknown_calls: int

    def as_document(self) -> dict[str, object]:
        """Render one owner's rows as an element of the receipt's `ledger_owners` array.

        Returns:
            The owner identifier and the three integer figures, with no amount invented for the
            unknown-basis rows: each of those is charged at its own scope's per-call ceiling, which
            this run does not know for another owner.
        """
        return {
            "owner_id": self.owner_id,
            "recorded_cost_micro_usd": self.recorded_cost_micro_usd,
            "records": self.records,
            "unknown_calls": self.unknown_calls,
        }


def _owner_ledgers(engine: Engine) -> tuple[OwnerLedger, ...]:
    """Read every owner's rows in the shared spend ledger, in owner order.

    Args:
        engine: Engine over the database holding `spend_ledger`.

    Returns:
        One reading per owner that holds rows. The read is over the whole table on purpose: the cap
        is the owner's, so a reader who wants the milestone's total needs every owner's figures and
        not only this run's.
    """
    unknown = SPEND_LEDGER.c.basis == SpendBasis.UNKNOWN.value
    statement = (
        select(
            SPEND_LEDGER.c.owner_id,
            func.count(SPEND_LEDGER.c.ledger_seq),
            func.coalesce(func.sum(SPEND_LEDGER.c.cost_micro_usd), 0),
            func.coalesce(func.sum(case((unknown, 1), else_=0)), 0),
        )
        .group_by(SPEND_LEDGER.c.owner_id)
        .order_by(SPEND_LEDGER.c.owner_id)
    )
    with connection_scope(engine) as connection:
        rows = connection.execute(statement).all()
    return tuple(
        OwnerLedger(
            owner_id=cast("str", row[0]),
            records=row[1],
            recorded_cost_micro_usd=row[2],
            unknown_calls=row[3],
        )
        for row in rows
    )


def _guard(engine: Engine, scope: Scope) -> LiveBudgetGuard:
    """Build the run's ledger guard over the database that holds the shared ledger.

    Args:
        engine: Engine over the database holding `spend_ledger` and its anchors. It is the
            milestone's shared ledger when one is configured, so this run's spend is charged where
            every other live card reads the balance, and the run's own data file otherwise.
        scope: Owner and journey the spend rows are scoped to.

    Returns:
        The guard, priced at this run's conservative envelope and the owner's cap.
    """
    return LiveBudgetGuard(
        ledger=SqliteSpendLedger(engine),
        scope=scope,
        model=_env(MODEL_ENV),
        cap_micro_usd=LEDGER_CAP_MICRO_USD,
        ceiling=MODEL_CEILING,
        clock=utc_now,
    )


@dataclass(slots=True)
class ModelStep:
    """What the model step produced: its ledger record, the answer and the suppressed texts.

    Attributes:
        model: The ledger's view of the step.
        answer: The answer's receipt, or `None` when the ledger refused the step.
        turn: The committed turn when one exists, else `None`.
        context: The rendered context the model answered, held in memory only.
    """

    model: ModelRecord
    answer: AnswerRecord | None
    turn: TutorTurn | None
    context: str


def _model_step(
    *,
    engine: Engine,
    ledger_engine: Engine,
    scope: Scope,
    preparation: SourcePackPreparation,
    activity: Activity,
    rubric: Rubric,
) -> ModelStep:
    """Run the one model generation under the ledger, or record why it did not run.

    Args:
        engine: Engine holding the migrated schema and every journey store.
        ledger_engine: Engine holding the shared spend ledger, which receives this run's rows.
        scope: Journey the lesson, session and turn belong to.
        preparation: The prepared pack the answer is grounded on.
        activity: The activity the lesson teaches.
        rubric: The frozen rubric the lesson displays.

    Returns:
        The ledger's record, the answer's receipt and the committed turn. A ledger that cannot cover
        the run's envelope, a provider failure or a budget refusal each become a recorded outcome
        rather than an exception.
    """
    ledger_scope = Scope(owner_id=scope.owner_id, journey_id=LEDGER_SCOPE_JOURNEY)
    guard = _guard(ledger_engine, ledger_scope)
    before = guard.account()
    run_id = f"run:{uuid7()}"
    try:
        guard.reserve(run_id)
    except RolewardError as refusal:
        return ModelStep(
            model=_skipped_model(refusal, before=before, model=_env(MODEL_ENV)),
            answer=None,
            turn=None,
            context="",
        )
    ensure_ledger_run(
        ledger_engine,
        scope=ledger_scope,
        run_id=run_id,
        operation=OPERATION,
        started_at=FIXED_TIME,
    )
    recorder = UsageRecorder(guard)
    gateway = LiveGateway(
        base_url=_env(ENDPOINT_ENV),
        model=_env(MODEL_ENV),
        api_key=SecretStr(_credential()),
        timeout_seconds=LLM_TIMEOUT_SECONDS,
        # One attempt: a retry after a possibly billed call would be a second spend this run may not
        # make, so the bound is zero rather than the adapter's own one-retry default.
        max_retries=0,
        before_call=guard.before_call,
        on_usage=recorder,
    )
    try:
        probe = gateway.probe()
    except LiveProviderError as failure:
        gateway.close()
        return ModelStep(
            model=_failed_model(
                failure,
                before=before,
                after=_read_after_failure(guard),
                records=len(guard.recorded),
                model=_env(MODEL_ENV),
            ),
            answer=_provider_answer(failure),
            turn=None,
            context="",
        )
    guard.record_usage(
        input_tokens=probe.usage.input_tokens,
        output_tokens=probe.usage.output_tokens,
        reported_cost=probe.usage.cost,
    )
    findings = tuple(finding.value for finding in probe.findings)
    # The probe's aggregate row is written; from here each completion records its own row.
    recorder.recording = True
    capturing = ContextCapturingGateway(gateway)
    try:
        answer, turn, context = _grounded_answer(
            scope=scope,
            engine=engine,
            preparation=preparation,
            activity=activity,
            rubric=rubric,
            gateway=capturing,
        )
    finally:
        gateway.close()
    records = guard.finish()
    after = guard.account()
    generation = _last_priced_record(records)
    return ModelStep(
        model=ModelRecord(
            skipped=False,
            skip_reason=None,
            model=_env(MODEL_ENV),
            probe_tokens=(probe.usage.input_tokens, probe.usage.output_tokens),
            answer_tokens=(
                None if generation is None else generation.input_tokens,
                None if generation is None else generation.output_tokens,
            ),
            probe_micro_usd=_price(probe.usage.input_tokens, probe.usage.output_tokens),
            answer_micro_usd=_price(
                None if generation is None else generation.input_tokens,
                None if generation is None else generation.output_tokens,
            ),
            total_micro_usd=_spent(records),
            ledger_before=before,
            ledger_after=after,
            records=len(records),
            findings=findings,
        ),
        answer=answer,
        turn=turn,
        context=context,
    )


def _read_after_failure(guard: LiveBudgetGuard) -> LedgerAccount:
    """Close a failed run's reservation and read the ledger the failed call moved.

    Args:
        guard: The run's guard, whose reservation the failed probe still holds.

    Returns:
        The account read after the failed call's row, if it wrote one.
    """
    guard.finish()
    return guard.account()


def _last_priced_record(records: Sequence[SpendRecord]) -> SpendRecord | None:
    """Return the generation's own spend row, which is the last row a run writes.

    Args:
        records: Every row the guard appended, oldest first; the first is the probe's aggregate.

    Returns:
        The last row when the run wrote more than the probe's aggregate, else `None`.
    """
    return records[-1] if len(records) > 1 else None


def _spent(records: Sequence[SpendRecord]) -> int:
    """Return the micro-USD this run spent, priced from its own ledger rows.

    Args:
        records: Every row the guard appended.

    Returns:
        The sum of the rows' costs, charging an unreported call at the per-call ceiling rather than
        zero, so the figure can never be smaller than what the run actually spent. The two ledger
        readings are printed beside it, so a balance that also moved for another reason stays
        visible rather than being folded into this figure.
    """
    return sum(
        MODEL_CEILING.per_call_micro_usd if record.cost_micro_usd is None else record.cost_micro_usd
        for record in records
    )


def _price(input_tokens: int | None, output_tokens: int | None) -> int:
    """Price one call's tokens at the published rates, in integer micro-USD.

    Args:
        input_tokens: Prompt tokens the provider reported, or `None` when it reported none.
        output_tokens: Completion tokens the provider reported, or `None` when it reported none.

    Returns:
        The price in integer micro-USD, or zero for a call with no reported tokens. A partial figure
        is priced from what was reported rather than invented, and the receipt keeps the `None` so
        the absence stays visible.
    """
    if input_tokens is None or output_tokens is None:
        return 0
    return price_micro_usd(input_tokens=input_tokens, output_tokens=output_tokens)


def _skipped_model(refusal: RolewardError, *, before: LedgerAccount, model: str) -> ModelRecord:
    """Build the model record of a step the ledger refused before any call.

    Args:
        refusal: The guard's refusal, whose closed code names the rule.
        before: The ledger account read before the reservation was attempted.
        model: Provider model identifier, for provenance only.

    Returns:
        A skipped record naming the closed code and the balance it compared, with no token and no
        cost: a refused call is not a free call, so it keeps `skipped` rather than a priced zero.
    """
    return ModelRecord(
        skipped=True,
        skip_reason=(
            f"{refusal.code.value}: the remaining balance is below the {MODEL_FLOOR_MICRO_USD} "
            "micro-USD this run's worst-case envelope needs, so no call was made"
        ),
        model=model,
        probe_tokens=(None, None),
        answer_tokens=(None, None),
        probe_micro_usd=0,
        answer_micro_usd=0,
        total_micro_usd=0,
        ledger_before=before,
        ledger_after=None,
        records=0,
    )


def _failed_model(
    failure: LiveProviderError,
    *,
    before: LedgerAccount,
    after: LedgerAccount,
    records: int,
    model: str,
) -> ModelRecord:
    """Build the model record of a probe the provider refused.

    Args:
        failure: The adapter's typed provider failure.
        before: The ledger account read before the reservation.
        after: The ledger account read after the failed call.
        records: Rows the guard appended.
        model: Provider model identifier.

    Returns:
        A non-skipped record whose findings name the closed failure kind and whose spend is whatever
        the failure recorded, never a priced zero.
    """
    return ModelRecord(
        skipped=False,
        skip_reason=None,
        model=model,
        probe_tokens=(None, None),
        answer_tokens=(None, None),
        probe_micro_usd=0,
        answer_micro_usd=0,
        total_micro_usd=max(0, after.spent_micro_usd - before.spent_micro_usd),
        ledger_before=before,
        ledger_after=after,
        records=records,
        findings=(failure.kind.value,),
    )


def _provider_answer(failure: LiveProviderError) -> AnswerRecord:
    """Build the answer receipt of a turn the provider stopped.

    Args:
        failure: The adapter's typed provider failure.

    Returns:
        An uncommitted answer receipt carrying the closed code and the stop reason, so a truncation
        is recorded as the partial it is rather than as a missing stage.
    """
    shape = failure.malformed_shape
    return AnswerRecord(
        committed=False,
        citations=0,
        resolved=0,
        unresolved=0,
        repair_used=False,
        manifest_passages=0,
        error_code=failure.code,
        finish_reason=None if shape is None else shape.finish_reason,
    )


def _grounded_answer(
    *,
    scope: Scope,
    engine: Engine,
    preparation: SourcePackPreparation,
    activity: Activity,
    rubric: Rubric,
    gateway: ContextCapturingGateway,
) -> tuple[AnswerRecord, TutorTurn | None, str]:
    """Commit one lesson and one session, then run the one cited answer over the prepared pack.

    Args:
        scope: Journey the lesson, session and turn belong to.
        engine: Engine whose stores the lesson, session and turn are written through.
        preparation: The prepared pack the lesson pins and the turn retrieves from.
        activity: The activity the lesson teaches.
        rubric: The frozen rubric the lesson displays.
        gateway: The capturing gateway the single generation goes through.

    Returns:
        The answer's receipt, the committed turn when one exists, and the rendered context. The
        context and the turn are returned only so the sanitiser test can prove they never reach a
        file; nothing prints or logs them.
    """
    pack = preparation.pack
    lessons = SqliteLessonStore(engine)
    sessions = SqliteSessionStore(engine)
    lessons.commit_lesson(
        scope,
        LessonCommit(
            lesson=_lesson(pack, activity, rubric),
            rubric_id=rubric.id,
            pack_status=pack.status,
            accepted_limited_pack=pack.status is LessonSourcePackStatus.LIMITED,
            limited_objective_ids=(),
            expected_version=None,
            created_at=FIXED_TIME,
        ),
    )
    session = StudySession(
        id=f"session:{uuid7()}",
        activity_id=activity.id,
        lesson_version=1,
        pack=SourcePackRef(pack_id=pack.id, version=pack.version),
        status=StudySessionStatus.ACTIVE,
    )
    sessions.create_session(scope, SessionCommit(session=session, created_at=FIXED_TIME))
    payload = TutorTurnPayload(
        replay_key=f"live-grounding-turn-{uuid7()}",
        session_id=session.id,
        expected_turn_index=1,
        message=LEARNER_MESSAGE,
        requested_assistance=AssistanceLevel.UNASSISTED,
    )
    stream = tutor_turn(
        scope,
        payload,
        records=SqliteRecordStore(engine),
        lessons=lessons,
        sessions=sessions,
        library=SqliteNotebookLibrary(engine),
        passages=SqlitePassageIndex(engine, clock=lambda: FIXED_TIME),
        memory=cast("TutorMemory", NoMemory()),
        gateway=gateway,
        clock=lambda: FIXED_TIME,
        limits=GROUNDING_LIMITS,
    )
    try:
        events = list(stream)
    except (LiveProviderError, RolewardError) as failure:
        return (_refused_answer(failure), None, gateway.context)
    terminal = _terminal(events)
    if terminal is None:
        return (
            AnswerRecord(
                committed=False,
                citations=0,
                resolved=0,
                unresolved=0,
                repair_used=False,
                manifest_passages=0,
                error_code=ErrorCode.PROVIDER_UNAVAILABLE,
            ),
            None,
            gateway.context,
        )
    turn = terminal.turn
    resolved = sum(
        1 for citation in turn.citations if citation.validation is CitationValidationState.VALIDATED
    )
    return (
        AnswerRecord(
            committed=True,
            citations=len(turn.citations),
            resolved=resolved,
            unresolved=len(turn.citations) - resolved,
            repair_used=terminal.repairs is not None and terminal.repairs > 0,
            manifest_passages=0 if turn.manifest is None else len(turn.manifest.passages),
        ),
        turn,
        gateway.context,
    )


def _refused_answer(failure: Exception) -> AnswerRecord:
    """Build the answer receipt of a turn a closed code stopped.

    Args:
        failure: The exception the turn raised: a provider failure or an engine refusal.

    Returns:
        An uncommitted answer receipt naming the closed code and, for a provider failure, its stop
        reason.
    """
    if isinstance(failure, LiveProviderError):
        return _provider_answer(failure)
    code = failure.code if isinstance(failure, RolewardError) else ErrorCode.INTERNAL
    return AnswerRecord(
        committed=False,
        citations=0,
        resolved=0,
        unresolved=0,
        repair_used=False,
        manifest_passages=0,
        error_code=code,
    )


def _terminal(events: Sequence[TutorTurnEvent]) -> TutorTurnCommitted | None:
    """Return the terminal committed event of one consumed stream, when it has one.

    Args:
        events: Every event the turn's stream emitted.

    Returns:
        The committed turn, or `None` when the stream ended without one, which is an interrupted
        answer rather than a defect.
    """
    for event in reversed(events):
        if isinstance(event, TutorTurnCommitted):
            return event
    return None


def _lesson(pack: LessonSourcePack, activity: Activity, rubric: Rubric) -> Lesson:
    """Build the one lesson version the session works through.

    Args:
        pack: The pack version the lesson pins.
        activity: The activity the lesson teaches.
        rubric: The rubric whose version the lesson displays.

    Returns:
        Lesson version 1 with this module's synthetic body and exercise and no lesson citation: the
        citations the receipt counts belong to the tutor turn, not to the lesson.
    """
    goal = objective()
    return Lesson(
        activity_id=activity.id,
        version=1,
        pack=SourcePackRef(pack_id=pack.id, version=pack.version),
        objective_id=goal.id,
        objective_version=goal.version,
        rubric_version=rubric.version,
        body=LESSON_BODY,
        exercise="Explain what a retried background job resumes from.",
        citations=(),
    )


def _prepare_pack(
    *,
    engine: Engine,
    scope: Scope,
    activity: Activity,
    rubric: Rubric,
    research: LivePackResearch,
    budget: ResearchBudget,
) -> SourcePackPreparation:
    """Prepare the one pack version this run answers from, in `live` mode.

    Args:
        engine: Engine whose library and passage index the preparation reads and writes.
        scope: Journey the pack belongs to.
        activity: Activity the pack is prepared for.
        rubric: The activity's frozen rubric, which adds one facet.
        research: The live research adapter over the recording search and extractor.
        budget: The one-query, one-source bounds the run is given.

    Returns:
        The preparation: the pack, its coverage, the sources it assessed and the research run.
    """
    return prepare_source_pack(
        scope,
        PackPreparationRequest(
            plan_id=activity.id,
            plan_version=1,
            activity_id=activity.id,
            objective=objective(),
            rubric=rubric,
            domain_hints=DOMAIN_HINTS,
            budget=budget,
        ),
        library=SqliteNotebookLibrary(engine),
        index=SqlitePassageIndex(engine, clock=lambda: FIXED_TIME),
        research=None,
        clock=lambda: FIXED_TIME,
        new_pack_id=lambda: f"pack:{uuid7()}",
        new_run_id=lambda: f"run:{uuid7()}",
        search_mode=PackSearchMode.LIVE,
        live_research=research,
    )


def _rights_labels(search: RecordingSearch) -> dict[str, tuple[str, str | None]]:
    """Read the reviewed rights and licence label of every provider that returned a hit.

    Args:
        search: The recording family whose outcomes name the providers that answered.

    Returns:
        Reviewed status and licence labels keyed by canonical locator, so a live source records the
        position the registry holds for the provider that found it. A provider with no reviewed row
        is absent rather than invented.
    """
    labels: dict[str, tuple[str, str | None]] = {}
    for outcome in search.outcomes:
        for result in outcome.results:
            row = provider_rights(result.provider)
            labels[result.url] = (row.status.value, row.licence)
    return labels


def _sources(
    preparation: SourcePackPreparation, *, rights: Mapping[str, tuple[str, str | None]]
) -> tuple[SourceRecord, ...]:
    """Render every evaluated source as a receipt record.

    Args:
        preparation: The finished preparation, whose cards carry provenance and reuse state.
        rights: Reviewed rights and licence labels keyed by canonical locator, so a live source
            records the position it is reused under.

    Returns:
        One record per source the preparation assessed, in its own order.
    """
    selected = set(preparation.pack.selected_snapshot_ids)
    records: list[SourceRecord] = []
    for source in preparation.sources:
        snapshot = source.snapshot
        locator = "" if source.provenance is None else source.provenance.canonical_url
        status, licence = rights.get(locator, (None, None))
        records.append(
            SourceRecord(
                snapshot_id=snapshot.id,
                locator=snapshot.locator,
                publisher=snapshot.publisher,
                provenance="live" if source.provenance is not None else "library",
                reuse_policy=snapshot.reuse_policy.value,
                rights_status=status,
                licence=licence,
                selected=snapshot.id in selected,
            )
        )
    return tuple(records)


def _family(provider: SearchProvider, outcomes: Sequence[SearchOutcome]) -> ProviderFamily:
    """Decide which search family actually answered, rather than which one was configured.

    Args:
        provider: The family the composition built, which is the free composite after a fallback.
        outcomes: The outcomes the run received, in order.

    Returns:
        `brave` only when the built family is Brave and it returned at least one hit; `free`
        otherwise, so a Brave run that fell back or answered nothing is never recorded as Brave.
    """
    answered = any(outcome.results for outcome in outcomes)
    if provider.name is SearchProviderName.BRAVE and answered:
        return ProviderFamily.BRAVE
    return ProviderFamily.FREE


def _passage_count(engine: Engine, scope: Scope, snapshot_id: str) -> int:
    """Count the indexed passages one snapshot produced, inside the caller's scope.

    Args:
        engine: Engine holding the derived passage rows.
        scope: Owner and journey the count is scoped to.
        snapshot_id: `source:<uuid7>` snapshot whose passages are counted.

    Returns:
        The number of passage rows for that snapshot. The count is read from the derived index's own
        table with the scope predicates applied, so a passage outside the journey is never counted.
    """
    with connection_scope(engine) as connection:
        rows = connection.execute(
            select(PASSAGES.c.passage_id).where(
                PASSAGES.c.owner_id == scope.owner_id,
                PASSAGES.c.journey_id == scope.journey_id,
                PASSAGES.c.source_id == snapshot_id,
            )
        ).all()
    return len(rows)


def _limits(budget: ResearchBudget) -> dict[str, int]:
    """Render the run's bounds as the receipt's `limits` object.

    Args:
        budget: The research budget the run was given.

    Returns:
        One integer per ceiling, plus the model envelope, so a reader can check the run stayed
        inside every bound it declares.
    """
    return {
        "fetched_sources": budget.max_fetched_sources,
        "fetch_seconds": budget.max_fetch_seconds,
        "model_calls": MODEL_CEILING.calls,
        "model_context_tokens": GROUNDING_LIMITS.max_context_tokens,
        "model_output_tokens": GROUNDING_LIMITS.max_output_tokens,
        "model_floor_micro_usd": MODEL_FLOOR_MICRO_USD,
        "queries": budget.max_queries,
        "results_per_query": budget.max_results_per_query,
        "tutor_repairs": GROUNDING_LIMITS.max_repairs,
    }


def _stages(
    *,
    preparation: SourcePackPreparation,
    search: SearchRecord,
    extraction: ExtractionRecord,
    answer: AnswerRecord | None,
    model: ModelRecord,
) -> tuple[StageReceipt, ...]:
    """Build one receipt per stage, in `Stage` order.

    Args:
        preparation: The finished preparation, whose coverage decides the goal and search states.
        search: The one search's counts.
        extraction: The one extraction's counts.
        answer: The one answer's receipt, or `None` when the ledger refused it.
        model: The ledger's view of the model step.

    Returns:
        The five stage receipts. A stage that ran with a limitation is `partial` and names the
        closed cause; a stage that did not run is `skipped` and says why.
    """
    unresolved = preparation.pack.unresolved_facets
    # The goal stage is the premise itself: the pack must have entered research with an unresolved
    # facet — otherwise nothing was missing and no search could have been justified — and it must
    # have left research `ready`. A pack that is still non-ready after its one search is the partial
    # this stage reports.
    goal_cause = None
    if not preparation.researched:
        goal_cause = "the goal derived no missing facet, so no search was justified"
    elif preparation.pack.status is not LessonSourcePackStatus.READY:
        goal_cause = (
            f"the pack is {preparation.pack.status.value} after its one search, with "
            f"{len(unresolved)} unresolved facet(s)"
        )
    search_cause = None
    if search.calls != 1:
        search_cause = f"the run issued {search.calls} queries"
    elif search.results == 0:
        search_cause = "the family returned no hits for the one query"
    elif search.provider_limits:
        search_cause = "at least one provider returned nothing usable: " + ", ".join(
            search.provider_limits
        )
    extraction_cause = None
    if extraction.extracted != 1:
        extraction_cause = (
            "the run extracted no page"
            if extraction.refused
            else "the run did not extract exactly one page"
        )
    elif extraction.passages == 0:
        extraction_cause = "the extracted page produced no indexed passage"
    answer_cause = None
    if answer is None:
        answer_cause = "the ledger refused the model step, so no answer was requested"
    elif not answer.committed:
        answer_cause = "the turn did not commit: " + (
            "no closed code" if answer.error_code is None else answer.error_code.value
        )
        if answer.finish_reason is not None:
            answer_cause += f", finish_reason {answer.finish_reason}"
    elif answer.citations == 0:
        answer_cause = "the answer committed without citing a retrieved passage"
    elif answer.unresolved:
        answer_cause = f"{answer.unresolved} citation(s) did not resolve structurally"
    elif answer.repair_used:
        answer_cause = "the turn spent a citation repair, which this run's limits disallow"
    return (
        StageReceipt(
            stage=Stage.GOAL,
            outcome=Outcome.PARTIAL if goal_cause else Outcome.OK,
            cause=goal_cause,
        ),
        StageReceipt(
            stage=Stage.SEARCH,
            outcome=Outcome.PARTIAL if search_cause else Outcome.OK,
            cause=search_cause,
        ),
        StageReceipt(
            stage=Stage.EXTRACTION,
            outcome=Outcome.PARTIAL if extraction_cause else Outcome.OK,
            cause=extraction_cause,
        ),
        StageReceipt(
            stage=Stage.ANSWER,
            outcome=(
                Outcome.SKIPPED
                if answer is None
                else Outcome.PARTIAL
                if answer_cause
                else Outcome.OK
            ),
            cause=answer_cause,
        ),
        StageReceipt(
            stage=Stage.MODEL_SMOKE,
            outcome=Outcome.SKIPPED if model.skipped else Outcome.OK,
            cause=model.skip_reason,
        ),
    )


def run_live_grounding(database_path: Path, *, ledger_path: Path | None = None) -> GroundingRun:
    """Run the one bounded live grounding journey and return its evidence.

    The order is the card's contract and is deliberately linear: prove the gap, prepare the goal,
    search once, extract once, answer once, and record every figure the ledger holds.

    Args:
        database_path: Migrated database the run's own journey data lives in. It holds synthetic
            sources, records, packs, lessons and sessions and is deleted with the test.
        ledger_path: The milestone's shared `spend_ledger`, or `None` to write this run's spend into
            the run's own file. The rows go to the shared ledger when one exists, because the cap is
            the owner's and every other live card reads the balance from there.

    Returns:
        The receipt and the texts the run produced, which stay in memory.

    Raises:
        RuntimeError: If the free search composite cannot be built, or a stage that must record its
            bound cannot be reached. A provider failure, a refused fetch or a ledger refusal is
            recorded instead of raised.
    """
    assert_goal_targets_the_corpus_gap()
    configured = _env(SEARCH_FAMILY_ENV) or ProviderFamily.FREE.value
    provider = build_search_provider(
        configured, api_key=_search_key(), timeout_seconds=SEARCH_TIMEOUT_SECONDS
    )
    if provider is None:
        # A Brave family with no credential is not an error: the free composite is what a deployment
        # without the optional key runs, so the run selects it and its receipt says `free`.
        provider = build_search_provider(ProviderFamily.FREE.value)
    if provider is None:
        raise RuntimeError("the free search composite could not be built")
    search = RecordingSearch(provider)
    extractor = RecordingExtractor(
        SafeHtmlExtractor(
            timeout_seconds=float(SEARCH_TIMEOUT_SECONDS),
            max_source_bytes=MAX_SOURCE_BYTES,
            max_retries=FETCH_RETRIES,
            allow_brave=provider.name is SearchProviderName.BRAVE,
        )
    )
    budget = ResearchBudget(
        max_queries=1,
        max_missing_topics=1,
        max_fetched_sources=1,
        max_results_per_query=RESULTS_PER_QUERY,
        max_extracted_bytes_per_source=MAX_SOURCE_BYTES,
        max_fetch_seconds=SEARCH_TIMEOUT_SECONDS,
    )
    engine = create_sqlite_engine(database_path)
    ledger_engine = engine if ledger_path is None else create_sqlite_engine(ledger_path)
    try:
        scope = _seed_scope(engine)
        activity, rubric = _record_goal(scope, engine)
        _seed_library(scope, engine)
        preparation = _prepare_pack(
            engine=engine,
            scope=scope,
            activity=activity,
            rubric=rubric,
            research=LivePackResearch(
                provider=search,
                extractor=extractor,
                new_source_id=lambda: f"source:{uuid7()}",
            ),
            budget=budget,
        )
        extraction_document = extractor.document(
            passages=(
                0
                if not extractor.extracted
                else _passage_count(engine, scope, extractor.extracted[0].snapshot.id)
            )
        )
        step = _model_step(
            engine=engine,
            ledger_engine=ledger_engine,
            scope=scope,
            preparation=preparation,
            activity=activity,
            rubric=rubric,
        )
        rights = _rights_labels(search)
        receipt = GroundingReceipt(
            provider_family=_family(provider, search.outcomes),
            configured_family=configured,
            model=_env(MODEL_ENV),
            corpus=SCENARIO_ID,
            goal_skill=GOAL_SKILL,
            facet="" if not preparation.facets else preparation.facets[0].label,
            pack_status=preparation.pack.status.value,
            search=search.document(),
            extraction=extraction_document,
            answer=step.answer,
            model_run=step.model,
            sources=_sources(preparation, rights=rights),
            stages=_stages(
                preparation=preparation,
                search=search.document(),
                extraction=extraction_document,
                answer=step.answer,
                model=step.model,
            ),
            limits=_limits(budget),
            owners=_owner_ledgers(ledger_engine),
            generated_at=datetime.now(tz=UTC),
        )
        page = "" if not extractor.extracted else (extractor.extracted[0].text or "")
        return GroundingRun(
            receipt=receipt,
            suppressed=SuppressedContent(
                prompt=step.context,
                answer="" if step.turn is None else step.turn.text,
                page=page,
            ),
        )
    finally:
        if ledger_engine is not engine:
            ledger_engine.dispose()
        engine.dispose()


def receipt_document(run: GroundingRun) -> dict[str, object]:
    """Return the receipt as the JSON-ready document both written files describe.

    Args:
        run: The finished run.

    Returns:
        The document `GroundingReceipt.as_document` renders, which is what the JSON file holds.
    """
    return run.receipt.as_document()


def write_receipt(run: GroundingRun, path: Path) -> None:
    """Write the JSON receipt as the run's durable evidence.

    Args:
        run: The finished run.
        path: Destination file; its parent directory is created.

    Returns:
        None. The file is UTF-8 with two-space indentation, sorted keys and exactly one trailing
        newline, so two runs of the same figures produce the same bytes.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(json.dumps(receipt_document(run), indent=2, sort_keys=True) + "\n")


def summary_document(run: GroundingRun) -> str:
    """Render the readable Markdown summary of one run.

    The summary is generated rather than written by hand, so it cannot drift from the JSON receipt
    beside it. It restates the figures, names every partial with its cause, and prints the sample
    statement, so a reader who opens only this file still knows what the run is worth.

    Args:
        run: The finished run.

    Returns:
        The Markdown text, ending with one newline.
    """
    receipt = run.receipt
    model = receipt.model_run
    lines = [
        "# I5 live grounding smoke receipt — B5.12",
        "",
        "One opt-in live journey: a goal with a missing facet, one search, one extraction and one",
        "cited answer, under the shared integer micro-USD ledger. It is generated from",
        "[live-grounding.json](live-grounding.json) by the run itself and is never edited by hand.",
        "",
        "## 1. What ran",
        "",
        "| Fact | Value |",
        "|---|---|",
        f"| Provider family actually used | `{receipt.provider_family.value}` |",
        f"| Provider family configured | `{receipt.configured_family}` |",
        f"| Model | `{receipt.model}` |",
        f"| Corpus the library was seeded from | `{receipt.corpus}` |",
        f"| Goal skill (reviewed seed entry) | `{receipt.goal_skill}` |",
        f"| Derived facet the search asked about | `{receipt.facet}` |",
        f"| Prepared pack status | `{receipt.pack_status}` |",
        f"| Generated at | `{receipt.generated_at.astimezone(UTC).isoformat()}` |",
        "",
        "## 2. The counts",
        "",
        "| Step | Counts |",
        "|---|---|",
    ]
    search = receipt.search
    if search is None:
        lines.append("| Search | none |")
    else:
        lines.extend(
            [
                f"| Queries issued | {search.calls} |",
                f"| Hits returned | {search.results} |",
                f"| Duplicate pages deduplicated | {search.duplicates} |",
                f"| Hits dropped by the per-query cap | {search.dropped_results} |",
                f"| Provider limits | {_listed(search.provider_limits)} |",
            ]
        )
    extraction = receipt.extraction
    if extraction is None:
        lines.append("| Extraction | none |")
    else:
        lines.extend(
            [
                f"| Fetches requested | {extraction.requested} |",
                f"| Fetches that produced a source | {extraction.extracted} |",
                f"| Refused fetches | {_listed(extraction.refused)} |",
                f"| Passages indexed from the extracted page | {extraction.passages} |",
                f"| Extraction mode | `{extraction.mode}` |",
                f"| Reuse state | `{extraction.reuse_policy}` |",
                f"| Every paragraph became a span | {extraction.spans_complete} |",
            ]
        )
    answer = receipt.answer
    if answer is None:
        lines.append("| Answer | not requested |")
    else:
        lines.extend(
            [
                f"| Answer committed | {answer.committed} |",
                f"| Citations | {answer.citations} |",
                f"| Citations whose span resolved | {answer.resolved} |",
                f"| Citations that did not resolve | {answer.unresolved} |",
                f"| Citation repair used | {answer.repair_used} |",
                f"| Passages in the turn's manifest | {answer.manifest_passages} |",
            ]
        )
    lines.extend(
        [
            "",
            "## 3. The ledger, in integer micro-USD",
            "",
            "The readings below are the balance of this run's own owner. The `spend_ledger`",
            "rows are owner-scoped while the $30 cap is the owner's, so this is not a sum over",
            "every developer owner the milestone has spent from.",
            "",
            "| Figure | Value |",
            "|---|---|",
            f"| Model step skipped | {model.skipped} |",
            f"| Skip reason | {model.skip_reason if model.skip_reason is not None else '—'} |",
            f"| Probe tokens (input / output) | {_tokens(model.probe_tokens)} |",
            f"| Answer tokens (input / output) | {_tokens(model.answer_tokens)} |",
            f"| Probe cost | {model.probe_micro_usd} |",
            f"| Answer cost | {model.answer_micro_usd} |",
            f"| Total for this run | {model.total_micro_usd} |",
            f"| Ledger rows appended | {model.records} |",
            f"| Probe findings | {_listed(model.findings)} |",
        ]
    )
    for label, account in (("before", model.ledger_before), ("after", model.ledger_after)):
        if account is None:
            continue
        lines.extend(
            [
                f"| Ledger {label}: cap | {account.cap_micro_usd} |",
                f"| Ledger {label}: opening charge | {account.opening_charge_micro_usd} |",
                f"| Ledger {label}: recorded cost | {account.recorded_cost_micro_usd} |",
                f"| Ledger {label}: unknown-basis rows | {account.unknown_calls} |",
                f"| Ledger {label}: total spent | {account.spent_micro_usd} |",
                f"| Ledger {label}: remaining | {account.remaining_micro_usd} |",
            ]
        )
    lines.extend(
        [
            "",
            "Every owner's rows in the shared ledger, read after the run. The figures above are",
            "this run's own scope; these are every scope the ledger holds, so the milestone total",
            "is the sum of the recorded costs plus the opening charge once, with each",
            "unknown-basis row charged at the ceiling of the window that priced it.",
            "",
            "| Owner | Records | Recorded micro-USD | Unknown-basis rows |",
            "|---|---|---|---|",
        ]
    )
    for owner in receipt.owners:
        lines.append(
            f"| `{owner.owner_id}` | {owner.records} | {owner.recorded_cost_micro_usd} | "
            f"{owner.unknown_calls} |"
        )
    lines.extend(
        [
            "",
            "## 4. The sources, with their rights",
            "",
            "| Snapshot | Publisher | Locator | Provenance | Reuse | Rights | Licence | Selected |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    for source in receipt.sources:
        lines.append(
            f"| `{source.snapshot_id}` | {source.publisher or '—'} | `{source.locator}` | "
            f"{source.provenance} | {source.reuse_policy} | {source.rights_status or '—'} | "
            f"{source.licence or '—'} | {source.selected} |"
        )
    lines.extend(["", "## 5. Every stage, and every partial", ""])
    for stage in receipt.stages:
        cause = "" if stage.cause is None else f" — {stage.cause}"
        lines.append(f"- `{stage.stage.value}`: **{stage.outcome.value}**{cause}")
    lines.extend(
        [
            "",
            "## 6. What this sample is worth",
            "",
            SAMPLE_STATEMENT,
            "",
            "## 7. What is not in this receipt",
            "",
            "No key or key fragment, no bearer header value, no bearer scheme, no prompt text, no",
            "response text and no fetched page text. The run scans both files for each of those",
            "before it reports, and it reports only that the scan passed: it never prints a value.",
            "",
        ]
    )
    return "\n".join(lines)


def _listed(values: Sequence[str]) -> str:
    """Render one tuple of closed labels for a Markdown cell.

    Args:
        values: Closed labels, possibly empty.

    Returns:
        The labels joined by commas, or an em dash for none, so a cell is never blank.
    """
    return "—" if not values else ", ".join(f"`{value}`" for value in values)


def _tokens(pair: tuple[int | None, int | None]) -> str:
    """Render one `(input, output)` token pair for a Markdown cell.

    Args:
        pair: The two figures, each possibly unreported.

    Returns:
        The figures as text, with `unknown` where the provider reported nothing (T30).
    """
    return " / ".join("unknown" if figure is None else str(figure) for figure in pair)


def credential_shaped_runs(text: str) -> tuple[str, ...]:
    """Find runs in one document that look like a credential rather than an identifier.

    The scan is structural on purpose: comparing a document against the key's value would require
    reading the secret into a test helper, and the rule this card sets is that a key is never
    compared, printed or measured. A run of 32 or more characters drawn from the credential
    alphabet, with no space, slash or colon to break it, is what a bearer token or an API key looks
    like; the run of hex digits inside a `source:<uuid7>` or `span:<uuid7>` identifier is the one
    long run this repository's own identifiers produce, so a UUID form is recognised and skipped.

    Args:
        text: The whole document to scan.

    Returns:
        The offending runs, each truncated to its first 8 characters so a failure message cannot
        become the leak it reports. Empty when the document carries no credential-shaped run.
    """
    offending: list[str] = []
    for run in _RUN_PATTERN.findall(text):
        if _is_identifier_form(run):
            continue
        offending.append(run[:8])
    return tuple(offending)


def _is_identifier_form(run: str) -> bool:
    """Report whether one long run is this repository's own identifier grammar.

    Args:
        run: A run of credential-alphabet characters.

    Returns:
        True for a lower-case hexadecimal canonical UUID with or without hyphens, which is what a
        `source:`, `span:`, `pack:`, `session:`, `journey:` or `run:` identifier ends in, and what a
        six-figure hexadecimal digest is not. A key is not restricted to hexadecimal, so this
        exemption cannot hide a real credential.
    """
    digits = run.replace("-", "")
    if len(run) == 36:
        return all(character in "0123456789abcdef-" for character in run) and run[8] == "-"
    return len(digits) == 32 and all(character in "0123456789abcdef" for character in digits)


def content_leaks(text: str, suppressed: SuppressedContent) -> tuple[str, ...]:
    """Report which suppressed texts appear, in whole or in a long run, inside one document.

    Args:
        text: The document to scan.
        suppressed: The run's own prompt, answer and page text.

    Returns:
        One short label per suppressed text the document reproduces, naming which one it was and
        never any of its characters. Empty when the document reproduces none of them.
    """
    leaks: list[str] = []
    for name, value in (
        ("prompt", suppressed.prompt),
        ("answer", suppressed.answer),
        ("page", suppressed.page),
    ):
        if value.strip() and _shares_a_run(text, value):
            leaks.append(name)
    return tuple(leaks)


def _shares_a_run(document: str, content: str) -> bool:
    """Report whether a document reproduces one content string, whole or in a long run.

    Args:
        document: The document to scan.
        content: The text whose presence is checked.

    Returns:
        True when the whole text appears, or when any `CONTENT_RUN_CHARS`-character window of it
        appears verbatim. A long shared window is a copy; a short phrase such as a lesson heading is
        not, and is deliberately not flagged.
    """
    if content in document:
        return True
    if len(content) <= CONTENT_RUN_CHARS:
        return False
    stride = CONTENT_RUN_CHARS // 2
    return any(
        content[start : start + CONTENT_RUN_CHARS] in document
        for start in range(0, len(content) - CONTENT_RUN_CHARS, stride)
    )


def assert_sanitised(documents: Mapping[str, str], suppressed: SuppressedContent) -> None:
    """Prove that every written document carries no secret and no content.

    Args:
        documents: The documents to scan, keyed by the name a failure message may use.
        suppressed: The run's own texts, which none of the documents may reproduce.

    Returns:
        None. The assertions are the check.

    Raises:
        AssertionError: If a document names an authentication marker, carries a credential-shaped
            run, or reproduces a prompt, an answer or a fetched page.
    """
    for name, text in documents.items():
        for marker in FORBIDDEN_MARKERS:
            assert marker not in text, f"{name} carries the authentication marker {marker!r}"
        assert not credential_shaped_runs(text), (
            f"{name} carries a credential-shaped run; the run reports the count, never the value"
        )
        assert not content_leaks(text, suppressed), (
            f"{name} reproduces run content ({', '.join(content_leaks(text, suppressed))})"
        )


def _fragment_shaped_document() -> str:
    """Build a document that carries a credential, to prove the two scanners are not vacuous.

    Returns:
        A short synthetic document holding a bearer header and one long token-shaped run. Every
        character here is invented; none of it is a key, an endpoint or a real identifier.
    """
    return (
        "Authorization: Bearer not-a-real-credential-PLACEHOLDERONLYAABBCCDDEEFF0011223344\n"
        "authorization marker above\n"
        "token: PLACEHOLDERONLYAAABBBCCCDDDEEEFFFGGGHHHIIIJJJKKKLLL\n"
    )


@pytest.mark.live
def test_live_grounding_runs_once_and_records_a_sanitised_receipt(
    migrated_database_template: Path,
    tmp_path: Path,
) -> None:
    """Run the one bounded live grounding journey and write both evidence documents.

    The run is opt-in and one shot: it skips without the network opt-in, the provider credential and
    the endpoint facts, and when it does run it makes exactly one search, one extraction and at most
    one generation. A timeout, a rate limit, a ledger refusal or a refused fetch is recorded as a
    partial rather than a failure; what fails the test is a lost stage, a bound crossed, or a
    document that leaks a secret or run content.

    Args:
        migrated_database_template: Session database migrated with `alembic upgrade head`, the
            source of the run's own data file.
        tmp_path: The test's private temporary directory, which holds that data file.
    """
    gate = live_gate()
    if not gate.allowed:
        pytest.skip(gate.reason)
    # Two files, deliberately. The run's journey data — synthetic sources, records, packs, lessons
    # and sessions — lives in a copy under `tmp_path` and is deleted with the test. Its spend is
    # charged to the milestone's shared ledger when one is configured, because that is where the
    # owner's cap is counted and where every other live card reads the balance.
    database_path = tmp_path / "roleward-live-grounding.sqlite3"
    shutil.copyfile(migrated_database_template, database_path)
    shared = database_path_from_env()
    run = run_live_grounding(database_path, ledger_path=shared if shared.exists() else None)
    receipt = run.receipt
    json_path = repository_root() / RECEIPT_RELATIVE_PATH
    summary_path = repository_root() / SUMMARY_RELATIVE_PATH
    write_receipt(run, json_path)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    with summary_path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(summary_document(run))

    # The bounds the card sets, asserted rather than assumed.
    assert receipt.provider_family in (ProviderFamily.BRAVE, ProviderFamily.FREE)
    assert receipt.search is not None, "the run issued its one search"
    assert receipt.search.calls == 1, "exactly one provider search was made"
    assert receipt.extraction is not None, "the run attempted one extraction"
    assert receipt.extraction.requested <= 1, "at most one page was fetched"
    assert receipt.model_run.records <= 2, "at most one probe row and one generation row"
    total = receipt.model_run.total_micro_usd
    assert 0 <= total <= LEDGER_CAP_MICRO_USD, "the run stayed inside the ledger cap"
    if receipt.model_run.ledger_after is not None:
        assert receipt.model_run.ledger_after.remaining_micro_usd >= 0, "the ledger never went over"
    if receipt.answer is not None and receipt.answer.committed:
        assert receipt.answer.repair_used is False, "the run's limits allow no citation repair"
    if receipt.provider_family is ProviderFamily.BRAVE:
        assert receipt.search.results > 0, "a Brave run recorded as brave must have answered"

    # Every partial the run recorded is named in its own document, so the lane never passes on a
    # silent limitation.
    for partial in receipt.partials():
        assert partial.cause is not None, f"{partial.stage.value} is partial without a cause"

    # The sanitiser scan the card describes, over the two files the run just wrote.
    documents = {
        "live-grounding.json": json_path.read_text(encoding="utf-8"),
        "live-grounding.md": summary_path.read_text(encoding="utf-8"),
    }
    assert_sanitised(documents, run.suppressed)
    assert SAMPLE_STATEMENT in documents["live-grounding.md"], "the summary states its own limits"


@pytest.mark.live
def test_the_sanitiser_scan_detects_a_planted_secret_and_planted_content() -> None:
    """Prove the two scanners are not vacuous, on a synthetic document holding one of each.

    This test contacts nothing and reads no credential: it builds a placeholder document, and it
    asserts that the same scanners the live test relies on refuse it. Without this, a passing
    sanitiser scan could mean only that the scanners never fired.
    """
    planted = _fragment_shaped_document()
    suppressed = SuppressedContent(
        prompt="A prompt sentence long enough to be recognised as a rendered turn context block.",
        answer="An answer sentence long enough to be recognised as a model response body.",
        page="A page paragraph long enough to be recognised as extracted source text.",
    )
    assert credential_shaped_runs(planted), "a long token-shaped run is detected"
    assert any(marker in planted for marker in FORBIDDEN_MARKERS), "an auth header is detected"
    assert not credential_shaped_runs('{"locator": "https://learn.microsoft.com/en-us/dotnet"}')
    assert content_leaks(f"{planted}\n{suppressed.page}", suppressed) == ("page",)
    assert content_leaks('{"schema": "live-grounding-receipt/v1"}', suppressed) == ()
