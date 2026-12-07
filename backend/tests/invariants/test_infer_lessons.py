"""INF-E04 invariants: on-demand and scheduled fixture lesson generation on frozen packs.

INF-E04 compares two ways to prepare the same lesson work: one lesson at the moment its activity
requests it, and bounded groups of eligible objectives prepared ahead. The comparison is only
meaningful if both arms read the same pinned packs, obey the same source decision, the same reviewed
scope and the repository's existing lesson validation, and produce the same lessons, the same
supporting citations and the same closed limitations. These tests are the gate for those properties,
and they are entirely offline: the suite's autouse guard stays in force, every pack, snapshot,
passage and scope is a synthetic in-memory fixture, and no test reads a credential, a provider or
the frozen scenario corpus.

What the twelve tests prove, and why each one matters:

* **The arrangement changes nothing but the grouping.** The same planned lessons, materialiser and
  packs produce equal outcomes under both arms; only the peak group size differs.
* **The source decision is read first.** Every materialiser call records the pack decision before
  anything else, a blocked pack never reaches the scope or the validator, and no delivered outcome
  can name a blocked decision.
* **A reused pack acquires nothing.** A stored pack version delivers its valid citations and spends
  no research query, while a freshly prepared ready pack reports the queries its own case pins.
* **A limited pack delivers only with its acceptance recorded.** A limited decision without the
  documented acceptance is a closed refusal, and the delivered one files as `partial`.
* **A blocked pack delivers nothing.** The retired pack version reports the closed blocked
  limitation, no citation and no body, and the other lessons still run.
* **The reviewed scope is enforced.** An ineligible skill target and a citation outside the
  reviewed candidates are refused by the scope with a closed reason, before a body exists.
* **Lesson validation still decides.** A citation pinned to another pack version is refused by the
  repository's own `validate_lesson_citations` with the named check, and an excluded source is
  refused by the scope at an exactly matching span.
* **Equivalent evidence keeps its own citation.** The two acceptable passages of the frozen claim
  are each delivered with the passage that was validated, never swapped for the other.
* **The scheduled group is bounded.** The executor never sees more than `MAX_GROUP_SIZE` lessons
  in one call, an on-demand arm always sees one, and a wider request is refused.
* **Outcomes are the plan's order, not completion's.** A reversed input, a reversed completion and a
  repeated run produce identical outcomes and identical report rows.
* **A row is scripted and empty of content.** Every row is scripted, unmeasured, buffered, carries
  unknown usage and no prompt, excerpt, locator, URL, credential or learner datum.
* **The boundary is static.** Neither the module under test nor this test module imports a
  transport, provider or credential reader, and the session network guard is still registered.
"""

from __future__ import annotations

import ast
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, cast

import pytest

from roleward.dev.fixtures import DEFAULT_EVALUATIONS_ROOT
from roleward.dev.inference_lessons import (
    BLOCKED_PACK_LIMITATION,
    LIMITED_ACCEPTANCE_RECORDED,
    MAX_GROUP_SIZE,
    SCRIPTED_REASON,
    Arrangement,
    Execute,
    LessonBenchmark,
    LessonOutcome,
    LessonWork,
    Materialise,
    PackDecision,
    PackRef,
    PlannedLesson,
    citation_key,
    run_groups,
    run_lesson_benchmark,
)
from roleward.dev.inference_report import (
    UNMEASURED,
    CountRecord,
    PhaseTimer,
    ReportRow,
    UsageRecord,
    report_document,
)
from roleward.engine.contracts.enums import CoverageState
from roleward.engine.contracts.notebook import (
    Citation,
    CitationValidationState,
    CoverageFacet,
    CoverageReport,
    LessonSourcePack,
    LessonSourcePackStatus,
)
from roleward.engine.contracts.requirements import RequirementBasis, RequirementPriority
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceSpan,
    SourceVisibility,
)
from roleward.engine.library.citations import CitationCheck
from roleward.engine.runtime.inference_scope import (
    CitationScope,
    InferenceScope,
    RequirementScope,
)
from roleward.engine.runtime.lesson import LessonCitationFailure, validate_lesson_citations

if TYPE_CHECKING:
    # Pyright resolves a first-party module from the repository root, while pytest puts `backend/`
    # on its import path and loads the same file as `tests.invariants...`. The runtime branch below
    # is the one pytest uses; this branch only gives the checker the fixture module's types.
    from backend.tests.invariants.inference_learning_fixtures import (
        LearningCase,
        load_learning_cases,
    )
else:
    from tests.invariants.inference_learning_fixtures import LearningCase, load_learning_cases

#: Backend root, resolved from this file so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: The developer module under test, read by the import scan.
MODULE_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "dev" / "inference_lessons.py"

#: This test module, read by the same scan so its own imports are proved offline.
TEST_PATH: Final[Path] = Path(__file__).resolve()

#: The session network guard, read as text so this module never imports `socket` itself.
CONFTEST_PATH: Final[Path] = Path(__file__).resolve().parents[1] / "conftest.py"

#: Module prefixes the benchmark may not import: a transport, a provider, an adapter or a CLI.
FORBIDDEN_IMPORT_PREFIXES: Final[tuple[str, ...]] = (
    "os",
    "socket",
    "ssl",
    "http",
    "urllib",
    "httpx",
    "requests",
    "aiohttp",
    "openai",
    "anthropic",
    "roleward.adapters",
    "roleward.api",
    "roleward.dev.live",
)

#: Closed credential shapes an offline module may never read.
CREDENTIAL_MARKERS: Final[tuple[str, ...]] = (
    "sk-",
    "api_key",
    "apikey",
    "bearer",
    "authorization:",
    "password",
    "secret",
)

#: The report row's closed field set: no field exists for a prompt, an excerpt or a credential.
ROW_KEYS: Final[frozenset[str]] = frozenset(
    {
        "case_id",
        "case_version",
        "counts",
        "live_disposition",
        "notes",
        "outcome",
        "sample_index",
        "scripted",
        "strategy",
        "timings",
        "transport",
        "unmeasured_reason",
        "usage",
        "variant",
    }
)

#: The frozen registry cases the standard comparison reads.
RESEARCH_CASE: Final[str] = "learning-research-001"
REUSED_CASE: Final[str] = "learning-pack-reused-001"
LIMITED_CASE: Final[str] = "learning-pack-limited-001"
LESSON_CASE: Final[str] = "learning-lesson-001"

#: Label of the hand-built blocked lesson.
#:
#: The registry's own notes say the corpus holds no blocked pack, so the outcome vocabulary
#: supports `blocked` without a case claiming it. This label is therefore a fixture label for the
#: one scenario the registry leaves open, and no registry expectation is claimed for it.
BLOCKED_CASE: Final[str] = "learning-lesson-blocked-001"

#: The frozen pins the lesson cases name, copied from the manifest and its expectations.
PACK_READY: Final[str] = "pack:0192c0de-0000-7000-8000-000000000001"
PACK_LIMITED: Final[str] = "pack:0192c0de-0000-7000-8000-000000000002"
BLOCKED_PACK_VERSION: Final[int] = 2
OBJECTIVE_RETRY: Final[str] = "objective:api-reliability-under-retry"
OBJECTIVE_IDEMPOTENCY: Final[str] = "objective:request-idempotency"

#: The retry snapshots the lesson case pins; the third is the one the scope excludes.
SNAPSHOT_PRIMARY: Final[str] = "source:0192c0de-1000-7000-8000-0000000003e9"
SNAPSHOT_SECONDARY: Final[str] = "source:0192c0de-1000-7000-8000-0000000003ea"
SNAPSHOT_EXCLUDED: Final[str] = "source:0192c0de-1000-7000-8000-0000000003eb"

#: The idempotency snapshots the limited pack selected.
SNAPSHOT_LIMITED_ONE: Final[str] = "source:0192c0de-1000-7000-8000-0000000003ec"
SNAPSHOT_LIMITED_TWO: Final[str] = "source:0192c0de-1000-7000-8000-0000000003ed"

#: The two passage identifiers the frozen lesson expectation pins for its one claim.
SPAN_PRIMARY: Final[str] = "span:0192c0de-2000-7000-8000-0000000007d1"
SPAN_SECONDARY: Final[str] = "span:0192c0de-2000-7000-8000-0000000007d2"

#: Two fixture-only passage identifiers: one in the excluded snapshot, one in the limited pack.
SPAN_EXCLUDED: Final[str] = "span:0192c0de-2000-7000-8000-0000000007d3"
SPAN_LIMITED_ONE: Final[str] = "span:0192c0de-2000-7000-8000-0000000007e1"

#: The requirement and skills of the frozen generation-scope labels.
#:
#: `learning-scope-labels.json` publishes one reviewed requirement, its one mapped skill and one
#: reviewed prerequisite; the unrelated skill is the label document's own `unmapped_skill` sample.
REQUIREMENT_ID: Final[str] = "requirement:01a24276-7600-71e9-a083-f938a911854c"
REQUIREMENT_VERSION: Final[int] = 1
MAPPED_SKILL: Final[str] = "skill:api-idempotency"
PREREQUISITE_SKILL: Final[str] = "skill:concurrency-fundamentals"
UNRELATED_SKILL: Final[str] = "skill:distributed-systems"

#: Fixture-local claim and coverage labels of the limited-pack lesson.
#:
#: The frozen limited case pins a pack, not a lesson claim, so the lesson over it states a claim
#: this fixture authors. The facet labels are the case's own covered facets.
CLAIM_IDEMPOTENCY: Final[str] = "A duplicate request replays the stored outcome."
FACET_RETRY: Final[str] = "retry delay includes jitter"
FACET_DEADLINE: Final[str] = "one absolute deadline bounds every retry"
FACET_IDEMPOTENCY_KEY: Final[str] = "one request key per client intent"
FACET_IDEMPOTENCY_REPLAY: Final[str] = "a duplicate request replays the stored outcome"
FACET_IDEMPOTENCY_MISSING: Final[str] = "cross-instance coordination for one request key"

#: The retention-window conflict and the explanation the limited pack records.
LIMITED_REASON: Final[str] = (
    "request-key retention window: the current note leaves the window to the product and fixes no "
    "duration"
)
LIMITED_EXPLANATION: Final[str] = (
    "No permitted synthetic passage covers cross-instance coordination for one request key."
)
BLOCKED_REASON: Final[str] = "both selected snapshots were withdrawn by the learner"
BLOCKED_EXPLANATION: Final[str] = (
    "No permitted source covers any mandatory facet of this objective."
)

#: Synthetic passage text length, wide enough for the largest pinned span end (880).
PASSAGE_TEXT_LENGTH: Final[int] = 900
PASSAGE_TEXT_UNIT: Final[str] = "Synthetic retry guidance for the fixture lesson. "

#: The fixed capture instant every synthetic snapshot records, so no test reads a clock.
CAPTURED_AT: Final[datetime] = datetime(2026, 12, 7, tzinfo=UTC)

#: The marker an excerpt leak would carry, asserted absent from every serialised report.
EXCERPT_MARKER: Final[str] = "Synthetic retry guidance"


class FakeClock:
    """Monotonic nanosecond clock that advances one millisecond per reading.

    It is a plain class rather than a frozen dataclass because a clock advances: every reading
    mutates both the current value and the read count, which a frozen value could not do.

    Attributes:
        reads: How many times a timer read the clock, so a test can prove the timing seam is the
            injected clock and not a wall clock.
    """

    def __init__(self, step_nanos: int = 1_000_000) -> None:
        """Start at zero and advance by `step_nanos` on every reading.

        Args:
            step_nanos: Nanoseconds added per reading; one millisecond by default.
        """
        self._step = step_nanos
        self._reading = 0
        self.reads = 0

    def __call__(self) -> int:
        """Return the next reading.

        Returns:
            The clock reading after advancing by one step, so every phase is at least one
            millisecond long and two runs over the same call sequence agree exactly.
        """
        self.reads += 1
        self._reading += self._step
        return self._reading


@dataclass(frozen=True, slots=True)
class _PinnedSpan:
    """One exact passage span the frozen lesson expectation pins.

    Attributes:
        span_id: `span:<uuid7>` identifier of the passage.
        snapshot_id: Snapshot the passage belongs to.
        start: Zero-based code-point offset of the first excerpt character.
        end: Exclusive code-point end, strictly greater than `start`.
        locator: Display locator the expectation pins for the passage.
    """

    span_id: str
    snapshot_id: str
    start: int
    end: int
    locator: str


@dataclass(frozen=True, slots=True)
class _Cite:
    """One citation a fixture lesson proposes.

    Attributes:
        span_id: Passage the claim rests on.
        pack_version: Another pack version to name, or `None` for the pinned pack's own version.
    """

    span_id: str
    pack_version: int | None = None


@dataclass(frozen=True, slots=True)
class _Proposal:
    """What the fixture materialiser proposes for one planned lesson.

    Attributes:
        requirement_id: Pinned requirement whose reviewed mapping the skill target must be.
        requirement_version: Exact requirement version the scope pins.
        skill_id: Skill the lesson names; the scope admits only a reviewed mapping of it.
        claim: The lesson body, authored by this fixture and never written to an outcome.
        citations: Citations to propose, in display order.
    """

    requirement_id: str
    requirement_version: int
    skill_id: str
    claim: str
    citations: tuple[_Cite, ...]


@dataclass(frozen=True, slots=True)
class _Evidence:
    """One synthetic snapshot and the text its passages slice.

    Attributes:
        snapshot: Captured snapshot record of the synthetic note.
        text: Its stored text, normalised once so span offsets address it.
    """

    snapshot: SourceSnapshot
    text: str

    def span(self, passage: _PinnedSpan) -> SourceSpan:
        """Return the validated span record of one pinned passage.

        Args:
            passage: Pinned passage inside this evidence's snapshot.

        Returns:
            The span whose excerpt is exactly this text's slice at the pinned offsets.

        Raises:
            AssertionError: If the passage belongs to another snapshot, which would make the
                fixture's excerpt the wrong text.
        """
        assert passage.snapshot_id == self.snapshot.id, "a passage slices its own snapshot"
        return SourceSpan(
            snapshot_id=passage.snapshot_id,
            start=passage.start,
            end=passage.end,
            excerpt=self.text[passage.start : passage.end],
            locator=passage.locator,
            index_state="indexed",
        )


@dataclass(frozen=True, slots=True)
class _PackFixture:
    """One pinned pack version, the decision a run reports for it and its citable evidence.

    Attributes:
        pack: The frozen pack record the lesson pins.
        decision: Source decision the materialiser reports before anything else runs.
        research_queries: Research queries the pack decision spent.
        passages: Citable passages of the pack, keyed by span identifier.
        evidence: Snapshot evidence, keyed by snapshot identifier.
    """

    pack: LessonSourcePack
    decision: PackDecision
    research_queries: int
    passages: Mapping[str, _PinnedSpan]
    evidence: Mapping[str, _Evidence]

    def citation(self, claim: str, cite: _Cite) -> Citation:
        """Build the citation one proposal names, exactly as the lesson would propose it.

        Args:
            claim: Lesson body the citation's claim span addresses.
            cite: Passage to cite and an optional other pack version.

        Returns:
            A citation naming the passage, its snapshot and its claim span. The validator never
            reads the proposal's own `support` or `validation`, and replaces both.

        Raises:
            AssertionError: If the passage is not one the pack may cite.
        """
        passage = self.passages[cite.span_id]
        return Citation(
            pack_id=self.pack.id,
            pack_version=self.pack.version if cite.pack_version is None else cite.pack_version,
            snapshot_id=passage.snapshot_id,
            span_id=passage.span_id,
            claim_start=0,
            claim_end=len(claim),
            display_locator=passage.locator,
            support=None,
            # The validator re-stamps its own outcome, so this proposal verdict is discarded.
            validation=CitationValidationState.VALIDATED,
        )

    def candidate(self, span_id: str) -> CitationScope:
        """Return the reviewed citation key of one passage of the pack.

        Args:
            span_id: Passage to key.

        Returns:
            The exact source, snapshot, version, span and facet the scope would admit.
        """
        passage = self.passages[span_id]
        snapshot = self.evidence[passage.snapshot_id].snapshot
        return CitationScope(
            source_id=snapshot.id,
            snapshot_id=passage.snapshot_id,
            version=snapshot.version,
            span_start=passage.start,
            span_end=passage.end,
            facet=None,
        )

    def spans(self) -> Mapping[str, SourceSpan]:
        """Return the pack's citable spans keyed by passage identifier.

        Returns:
            One validated span per citable passage, excerpt included.
        """
        return MappingProxyType(
            {
                span_id: self.evidence[passage.snapshot_id].span(passage)
                for span_id, passage in self.passages.items()
            }
        )

    def snapshots(self) -> Mapping[str, SourceSnapshot]:
        """Return the snapshots the pack read, keyed by identifier.

        Returns:
            One snapshot per evidence record the fixture holds.
        """
        return MappingProxyType(
            {snapshot_id: item.snapshot for snapshot_id, item in self.evidence.items()}
        )

    def source_texts(self) -> Mapping[str, str]:
        """Return the stored text of each snapshot, keyed by identifier.

        Returns:
            The synthetic text each passage offsets into.
        """
        return MappingProxyType(
            {snapshot_id: item.text for snapshot_id, item in self.evidence.items()}
        )


@dataclass(frozen=True, slots=True)
class _World:
    """The pinned packs and proposals one fixture run may materialise.

    Attributes:
        packs: One pack fixture per planned lesson key.
        proposals: One proposal per planned lesson that reaches generation.
    """

    packs: Mapping[tuple[str, int], _PackFixture]
    proposals: Mapping[tuple[str, int], _Proposal]

    def materialiser(
        self, arrangement: Arrangement, *, accept_limited: bool = True
    ) -> _FixtureMaterialiser:
        """Build a fresh scripted materialiser for one arm.

        Args:
            arrangement: Arm the reported outcomes must name.
            accept_limited: Whether a limited pack's documented acceptance is recorded.

        Returns:
            The materialiser, with an empty call trace.
        """
        return _FixtureMaterialiser(
            arrangement=arrangement,
            packs=self.packs,
            proposals=self.proposals,
            accept_limited=accept_limited,
        )


class _FixtureMaterialiser:
    """The one scripted lesson materialiser both arrangements drive.

    It reads the pack decision first, asks the reviewed scope before a body exists, and runs the
    repository's existing `validate_lesson_citations`. It adds no rule of its own and writes no
    text: the outcome carries closed labels and citation keys only.
    """

    def __init__(
        self,
        *,
        arrangement: Arrangement,
        packs: Mapping[tuple[str, int], _PackFixture],
        proposals: Mapping[tuple[str, int], _Proposal],
        accept_limited: bool = True,
    ) -> None:
        """Store the world one arm materialises and start an empty call trace.

        Args:
            arrangement: Arm the reported outcomes name.
            packs: Pack fixtures keyed by planned lesson key.
            proposals: Proposals keyed by planned lesson key.
            accept_limited: Whether a limited pack's acceptance is recorded.
        """
        self._arrangement = arrangement
        self._packs = packs
        self._proposals = proposals
        self._accept_limited = accept_limited
        self.trace: list[tuple[tuple[str, int], tuple[str, ...]]] = []

    def __call__(self, planned: PlannedLesson) -> LessonOutcome:
        """Materialise one planned lesson and record the steps it took, in order.

        Args:
            planned: Lesson to materialise.

        Returns:
            The closed outcome the fixture reports for it.

        Raises:
            AssertionError: If the world holds no pack for the planned lesson, which would make the
                fixture answer a pack it never pinned.
        """
        key = (planned.case_id, planned.case_version)
        fixture = self._packs.get(key)
        if fixture is None:
            raise AssertionError(f"the fixture holds no pinned pack for {key[0]} v{key[1]}")
        steps: list[str] = ["pack_decision"]
        outcome = self._report(planned, fixture, steps)
        self.trace.append((key, tuple(steps)))
        return outcome

    def _report(
        self, planned: PlannedLesson, fixture: _PackFixture, steps: list[str]
    ) -> LessonOutcome:
        """Report one lesson after reading its source decision, scope and citations.

        Args:
            planned: Lesson to materialise.
            fixture: Pinned pack of that lesson.
            steps: Step ledger the call appends to, in the order the steps run.

        Returns:
            The closed outcome the fixture reports.

        Raises:
            AssertionError: If a lesson that reaches generation has no proposal in the world.
        """
        # The source decision is read first. A blocked pack stops the lesson before the scope or the
        # validator is consulted, and a limited pack delivers only with its acceptance recorded.
        if fixture.decision is PackDecision.BLOCKED:
            return self._outcome(
                planned,
                fixture,
                delivered=False,
                limitations=(BLOCKED_PACK_LIMITATION,),
                refused_reason=None,
            )
        if fixture.decision is PackDecision.LIMITED and not self._accept_limited:
            steps.append("acceptance")
            return self._outcome(
                planned,
                fixture,
                delivered=False,
                limitations=(),
                refused_reason="limited_pack_not_accepted",
            )
        proposal = self._proposals.get((planned.case_id, planned.case_version))
        if proposal is None:
            raise AssertionError(f"the fixture holds no proposal for {planned.case_id}")
        # The reviewed scope is asked before a body exists: an ineligible skill target or an
        # unauthorised passage is a closed refusal, never a lesson to be checked afterwards.
        steps.append("scope")
        refusal = _scope_refusal(planned.scope, fixture, proposal)
        if refusal is not None:
            return self._outcome(
                planned, fixture, delivered=False, limitations=(), refused_reason=refusal
            )
        # The repository's own validator decides whether every citation resolves against the pack.
        steps.append("validating")
        try:
            validated = validate_lesson_citations(
                tuple(fixture.citation(proposal.claim, cite) for cite in proposal.citations),
                claim_text=proposal.claim,
                pack=fixture.pack,
                passages=fixture.spans(),
                snapshots=fixture.snapshots(),
                source_texts=fixture.source_texts(),
            )
        except LessonCitationFailure:
            return self._outcome(
                planned,
                fixture,
                delivered=False,
                limitations=(),
                refused_reason="citation_validation_failed",
            )
        steps.append("delivered")
        limitations = (
            (LIMITED_ACCEPTANCE_RECORDED,) if fixture.decision is PackDecision.LIMITED else ()
        )
        return self._outcome(
            planned,
            fixture,
            delivered=True,
            limitations=limitations,
            refused_reason=None,
            citation_keys=tuple(citation_key(item) for item in validated),
        )

    def _outcome(
        self,
        planned: PlannedLesson,
        fixture: _PackFixture,
        *,
        delivered: bool,
        limitations: tuple[str, ...],
        refused_reason: str | None,
        citation_keys: tuple[str, ...] = (),
    ) -> LessonOutcome:
        """Build the closed outcome one fixture materialisation reports.

        Args:
            planned: Lesson being materialised.
            fixture: Pinned pack of that lesson.
            delivered: Whether a validated lesson body was delivered.
            limitations: Closed limitation labels the lesson records.
            refused_reason: Closed refusal reason, or `None`.
            citation_keys: Keys of the citations the validator accepted.

        Returns:
            The outcome the harness records.
        """
        return LessonOutcome(
            case_id=planned.case_id,
            arrangement=self._arrangement,
            decision=fixture.decision,
            delivered=delivered,
            citation_keys=citation_keys,
            limitations=limitations,
            refused_reason=refused_reason,
            research_queries=fixture.research_queries,
        )


class _RecordingExecutor:
    """Executor that materialises each handed lesson and records the batch sizes it saw.

    Attributes:
        sizes: Number of lessons each `execute` call was handed, in call order.
    """

    def __init__(self) -> None:
        """Start with no recorded batch."""
        self.sizes: list[int] = []

    def __call__(self, work: Sequence[LessonWork]) -> Sequence[LessonOutcome]:
        """Run one hand-over group in order and record its size.

        Args:
            work: Lessons the harness handed over.

        Returns:
            One outcome per lesson, in the same order.
        """
        self.sizes.append(len(work))
        return tuple(item() for item in work)


class _ReverseExecutor:
    """Executor that completes a group backwards but answers it in hand-over order.

    It models completion order without thread concurrency: the answers are re-ordered before the
    harness sees them, so only the harness's own pairing can keep the outcome list deterministic.
    """

    def __call__(self, work: Sequence[LessonWork]) -> Sequence[LessonOutcome]:
        """Materialise the group in reverse and answer in hand-over order.

        Args:
            work: Lessons the harness handed over.

        Returns:
            One outcome per lesson, in hand-over order.
        """
        completed = [item() for item in reversed(work)]
        return tuple(reversed(completed))


@lru_cache(maxsize=1)
def _cases() -> Mapping[tuple[str, int], LearningCase]:
    """Load the frozen learning cases once, keyed by case identifier and version.

    Returns:
        Every frozen case, each carrying its pinned expectation.
    """
    return MappingProxyType(
        {
            (case.case_id, case.version): case
            for case in load_learning_cases(DEFAULT_EVALUATIONS_ROOT)
        }
    )


def _case(case_id: str) -> LearningCase:
    """Return the one frozen case with this identifier at version 1.

    Args:
        case_id: Case identifier to select.

    Returns:
        The frozen case.

    Raises:
        AssertionError: If the registry holds no such case, because an experiment must then be
            re-pinned rather than silently measuring another input.
    """
    case = _cases().get((case_id, 1))
    assert case is not None, f"{case_id} v1 is not in the frozen learning registry"
    return case


def _pinned_queries(case: LearningCase) -> int:
    """Read the query count one frozen case's expectation pins.

    Args:
        case: Frozen case whose expectation states `queries_spent`.

    Returns:
        The pinned query count.

    Raises:
        AssertionError: If the case carries no expectation or the fact is not a count.
    """
    expectation = case.expectation
    assert expectation is not None, f"{case.case_id} carries its expectation"
    value = expectation.facts["queries_spent"]
    assert isinstance(value, int) and not isinstance(value, bool) and value >= 0, (
        "queries_spent is a non-negative count"
    )
    return value


def _pinned_text(case: LearningCase, key: str) -> str:
    """Read one text fact a frozen case's expectation pins.

    Args:
        case: Frozen case whose expectation states the fact.
        key: Fact name, for example `activity_id`.

    Returns:
        The pinned text.

    Raises:
        AssertionError: If the case carries no expectation or the fact is not non-empty text.
    """
    expectation = case.expectation
    assert expectation is not None, f"{case.case_id} carries its expectation"
    value = expectation.facts[key]
    assert isinstance(value, str) and value, f"{key} is non-empty text"
    return value


def _frozen_alternatives(case: LearningCase) -> tuple[_PinnedSpan, ...]:
    """Read the exact passage spans one frozen lesson expectation pins for its claim.

    Args:
        case: Frozen lesson case carrying its expectation.

    Returns:
        One pinned span per acceptable passage, in stored order.

    Raises:
        AssertionError: If the case carries no expectation, the fact is not the documented list of
            claims, or a claim pins no acceptable passage.
    """
    expectation = case.expectation
    assert expectation is not None, "the frozen lesson case carries its expectation"
    raw = expectation.facts["citation_alternatives"]
    assert isinstance(raw, Sequence) and not isinstance(raw, str), (
        "citation_alternatives is a sequence of claims"
    )
    spans: list[_PinnedSpan] = []
    for claim in cast("Sequence[Mapping[str, object]]", raw):
        alternatives = claim["alternatives"]
        assert isinstance(alternatives, Sequence) and not isinstance(alternatives, str), (
            "each claim pins its acceptable passages"
        )
        for span in cast("Sequence[Mapping[str, object]]", alternatives):
            spans.append(_pinned_span(span))
    assert spans, "the frozen lesson case pins at least one acceptable passage"
    return tuple(spans)


def _pinned_span(raw: Mapping[str, object]) -> _PinnedSpan:
    """Read one pinned passage span from an expectation fact.

    Args:
        raw: One raw span object of the `citation_alternatives` fact.

    Returns:
        The typed pinned span.

    Raises:
        AssertionError: If a field is not the documented type or the span is empty.
    """
    start = _fact_int(raw["start"])
    end = _fact_int(raw["end"])
    assert end > start, "a pinned passage span has an exclusive end after its start"
    return _PinnedSpan(
        span_id=_fact_text(raw["span_id"]),
        snapshot_id=_fact_text(raw["snapshot_id"]),
        start=start,
        end=end,
        locator=_fact_text(raw["locator"]),
    )


def _fact_text(value: object) -> str:
    """Return one non-empty text fact, or refuse it.

    Args:
        value: Raw fact value.

    Returns:
        The text.

    Raises:
        AssertionError: If the value is not non-empty text.
    """
    assert isinstance(value, str) and value, "a text fact is non-empty text"
    return value


def _fact_int(value: object) -> int:
    """Return one integer fact, or refuse it.

    Args:
        value: Raw fact value.

    Returns:
        The integer.

    Raises:
        AssertionError: If the value is not an integer, or is a boolean.
    """
    assert isinstance(value, int) and not isinstance(value, bool), "an offset fact is an integer"
    return value


def _frozen_span(span_id: str) -> _PinnedSpan:
    """Return one pinned passage of the frozen lesson expectation.

    Args:
        span_id: Passage identifier to select.

    Returns:
        The pinned span.

    Raises:
        AssertionError: If the frozen expectation pins no passage with that identifier.
    """
    for span in _frozen_alternatives(_case(LESSON_CASE)):
        if span.span_id == span_id:
            return span
    raise AssertionError(f"the frozen lesson expectation pins no passage {span_id}")


def _passage_text() -> str:
    """Return the deterministic synthetic text every note stores.

    Returns:
        A repeated fixture sentence cut to `PASSAGE_TEXT_LENGTH` code points, so the pinned span
        offsets resolve and no excerpt is ever real source material.
    """
    repeats = _concatenate(PASSAGE_TEXT_LENGTH)
    return repeats[:PASSAGE_TEXT_LENGTH]


def _concatenate(length: int) -> str:
    """Return enough repetitions of the fixture sentence to cover one text length.

    Args:
        length: Required code-point length.

    Returns:
        The repeated sentence, at least `length` code points long.
    """
    return PASSAGE_TEXT_UNIT * (length // len(PASSAGE_TEXT_UNIT) + 1)


def _snapshot(snapshot_id: str, *, title: str, locator: str) -> SourceSnapshot:
    """Build one synthetic captured snapshot.

    Args:
        snapshot_id: `source:<uuid7>` identifier of the snapshot.
        title: Human-readable title shown on a citation.
        locator: Relative fixture locator the note was read from.

    Returns:
        A permitted, journey-private synthetic snapshot at version 1.
    """
    return SourceSnapshot(
        id=snapshot_id,
        version=1,
        kind="documentation",
        title=title,
        publisher="Synthetic fixture",
        locator=locator,
        access_state=SourceAccessState.AVAILABLE,
        reuse_policy=SourceReusePolicy.PERMITTED,
        extraction_status="extracted",
        content_hash=f"synthetic-content-{snapshot_id}",
        fetched_at=CAPTURED_AT,
        applicability="synthetic retry note for the fixture lesson at version 1",
        visibility=SourceVisibility.JOURNEY_PRIVATE,
    )


def _evidence() -> Mapping[str, _Evidence]:
    """Build the synthetic snapshot evidence the retry packs cite.

    Returns:
        Evidence for the two selected snapshots and the one the learner excluded, keyed by
        identifier.
    """
    text = _passage_text()
    return MappingProxyType(
        {
            SNAPSHOT_PRIMARY: _Evidence(
                snapshot=_snapshot(
                    SNAPSHOT_PRIMARY,
                    title="REL-01 synthetic retry note",
                    locator="evaluations/scenarios/i2-i4/sources/rel-01.md",
                ),
                text=text,
            ),
            SNAPSHOT_SECONDARY: _Evidence(
                snapshot=_snapshot(
                    SNAPSHOT_SECONDARY,
                    title="REL-02 synthetic retry note",
                    locator="evaluations/scenarios/i2-i4/sources/rel-02.md",
                ),
                text=text,
            ),
            SNAPSHOT_EXCLUDED: _Evidence(
                snapshot=_snapshot(
                    SNAPSHOT_EXCLUDED,
                    title="REL-03 synthetic retry note",
                    locator="evaluations/scenarios/i2-i4/sources/rel-03.md",
                ),
                text=text,
            ),
        }
    )


def _limited_evidence() -> Mapping[str, _Evidence]:
    """Build the synthetic evidence the limited pack cites.

    Returns:
        Evidence for the two snapshots that pack selected, keyed by identifier.
    """
    text = _passage_text()
    return MappingProxyType(
        {
            SNAPSHOT_LIMITED_ONE: _Evidence(
                snapshot=_snapshot(
                    SNAPSHOT_LIMITED_ONE,
                    title="IDM-01 synthetic idempotency note",
                    locator="evaluations/scenarios/i2-i4/sources/idm-01.md",
                ),
                text=text,
            ),
            SNAPSHOT_LIMITED_TWO: _Evidence(
                snapshot=_snapshot(
                    SNAPSHOT_LIMITED_TWO,
                    title="IDM-02 synthetic idempotency note",
                    locator="evaluations/scenarios/i2-i4/sources/idm-02.md",
                ),
                text=text,
            ),
        }
    )


def _retry_passages() -> Mapping[str, _PinnedSpan]:
    """Return the retry pack's citable passages, keyed by span identifier.

    Returns:
        The two frozen alternative spans and the excluded snapshot's fixture-only span. The
        excluded span carries fixture offsets because no expectation pins it: the scope refuses it
        before any validator reads it.
    """
    passages = {span.span_id: span for span in _frozen_alternatives(_case(LESSON_CASE))}
    passages[SPAN_EXCLUDED] = _PinnedSpan(
        span_id=SPAN_EXCLUDED,
        snapshot_id=SNAPSHOT_EXCLUDED,
        start=500,
        end=700,
        locator="REL-03 section 1, Note",
    )
    return MappingProxyType(passages)


def _limited_passages() -> Mapping[str, _PinnedSpan]:
    """Return the limited pack's citable passages, keyed by span identifier.

    Returns:
        One fixture passage per covered facet of the limited pack.
    """
    return MappingProxyType(
        {
            SPAN_LIMITED_ONE: _PinnedSpan(
                span_id=SPAN_LIMITED_ONE,
                snapshot_id=SNAPSHOT_LIMITED_ONE,
                start=120,
                end=420,
                locator="IDM-01 section 2, Guidance",
            ),
        }
    )


def _pack(
    *,
    pack_id: str,
    version: int,
    activity_id: str,
    objective_id: str,
    objective_version: int,
    status: LessonSourcePackStatus,
    selected: tuple[str, ...],
    excluded: tuple[str, ...],
    facets: tuple[CoverageFacet, ...],
    unresolved: tuple[str, ...] = (),
    reasons: tuple[str, ...] = (),
    explanation: str | None = None,
) -> LessonSourcePack:
    """Build one frozen pack version from the fixture's own pins and coverage.

    Args:
        pack_id: `pack:<uuid7>` identifier of the pack.
        version: Pack version this record carries.
        activity_id: Activity the pack was prepared for.
        objective_id: Objective the coverage was computed against.
        objective_version: Exact objective version the coverage describes.
        status: Ready, limited or blocked.
        selected: Snapshots the pack selected.
        excluded: Snapshots the learner deselected.
        facets: One coverage facet per objective facet.
        unresolved: Facets the pack could not resolve.
        reasons: Why the pack is limited or blocked.
        explanation: The explanation a learner reads for a non-ready pack.

    Returns:
        The validated pack version.
    """
    return LessonSourcePack(
        id=pack_id,
        version=version,
        activity_id=activity_id,
        objective_id=objective_id,
        objective_version=objective_version,
        selected_snapshot_ids=selected,
        coverage=CoverageReport(facets=facets),
        policy_version="synthetic-source-policy-v1",
        user_exclusions=excluded,
        status=status,
        unresolved_facets=unresolved,
        reasons=reasons,
        explanation=explanation,
    )


def _ready_pack(activity_id: str) -> LessonSourcePack:
    """Build the frozen ready pack both the research and the lesson cases pin.

    Args:
        activity_id: Activity the frozen expectation says the pack was prepared for.

    Returns:
        Pack version 1 with both retry facets covered by the two frozen alternative passages, and
        the third snapshot recorded as the learner's exclusion.
    """
    return _pack(
        pack_id=PACK_READY,
        version=1,
        activity_id=activity_id,
        objective_id=OBJECTIVE_RETRY,
        objective_version=1,
        status=LessonSourcePackStatus.READY,
        selected=(SNAPSHOT_PRIMARY, SNAPSHOT_SECONDARY),
        excluded=(SNAPSHOT_EXCLUDED,),
        facets=(
            CoverageFacet(
                facet=FACET_RETRY, status=CoverageState.COVERED, passage_ids=(SPAN_PRIMARY,)
            ),
            CoverageFacet(
                facet=FACET_DEADLINE, status=CoverageState.COVERED, passage_ids=(SPAN_SECONDARY,)
            ),
        ),
    )


def _limited_pack(activity_id: str) -> LessonSourcePack:
    """Build the frozen limited pack the limited case pins.

    Args:
        activity_id: Activity the frozen expectation says the pack was prepared for.

    Returns:
        Pack version 1 with two covered facets and one named unresolved facet, so the lesson can be
        delivered only with explicit acceptance.
    """
    return _pack(
        pack_id=PACK_LIMITED,
        version=1,
        activity_id=activity_id,
        objective_id=OBJECTIVE_IDEMPOTENCY,
        objective_version=1,
        status=LessonSourcePackStatus.LIMITED,
        selected=(SNAPSHOT_LIMITED_ONE, SNAPSHOT_LIMITED_TWO),
        excluded=(),
        facets=(
            CoverageFacet(
                facet=FACET_IDEMPOTENCY_KEY,
                status=CoverageState.COVERED,
                passage_ids=(SPAN_LIMITED_ONE,),
            ),
            CoverageFacet(facet=FACET_IDEMPOTENCY_REPLAY, status=CoverageState.PARTIAL),
            CoverageFacet(facet=FACET_IDEMPOTENCY_MISSING, status=CoverageState.MISSING),
        ),
        unresolved=(FACET_IDEMPOTENCY_MISSING,),
        reasons=(LIMITED_REASON,),
        explanation=LIMITED_EXPLANATION,
    )


def _blocked_pack(activity_id: str) -> LessonSourcePack:
    """Build the blocked pack version the hand-built blocked lesson pins.

    Args:
        activity_id: Activity the retired pack version was prepared for.

    Returns:
        Pack version 2 of the ready pack, with no selected snapshot because both were withdrawn, and
        every mandatory facet unresolved.
    """
    return _pack(
        pack_id=PACK_READY,
        version=BLOCKED_PACK_VERSION,
        activity_id=activity_id,
        objective_id=OBJECTIVE_RETRY,
        objective_version=1,
        status=LessonSourcePackStatus.BLOCKED,
        selected=(),
        excluded=(SNAPSHOT_PRIMARY, SNAPSHOT_SECONDARY),
        facets=(
            CoverageFacet(facet=FACET_RETRY, status=CoverageState.MISSING),
            CoverageFacet(facet=FACET_DEADLINE, status=CoverageState.MISSING),
        ),
        unresolved=(FACET_RETRY, FACET_DEADLINE),
        reasons=(BLOCKED_REASON,),
        explanation=BLOCKED_EXPLANATION,
    )


def _lesson_scope() -> InferenceScope:
    """Build the reviewed allowlist the lesson case's generation must obey.

    The scope is assembled from the frozen generation-scope labels: one reviewed requirement pinned
    at version 1 with its one mapped skill and one reviewed prerequisite, the two acceptable
    citation candidates of the frozen claim, and the learner's exclusion of the third snapshot.

    Returns:
        The frozen allowlist a lesson proposal may select from.
    """
    primary = _frozen_span(SPAN_PRIMARY)
    secondary = _frozen_span(SPAN_SECONDARY)
    return InferenceScope(
        requirement_scopes=(
            RequirementScope(
                requirement_id=REQUIREMENT_ID,
                requirement_version=REQUIREMENT_VERSION,
                skill_ids=(MAPPED_SKILL,),
                prerequisite_skill_ids=(PREREQUISITE_SKILL,),
                basis=RequirementBasis.INFERRED,
                priority=RequirementPriority.UNCERTAIN,
            ),
        ),
        objective_ids=(OBJECTIVE_RETRY,),
        citation_candidates=(_candidate(primary), _candidate(secondary)),
        excluded_source_ids=(SNAPSHOT_EXCLUDED,),
    )


def _candidate(passage: _PinnedSpan) -> CitationScope:
    """Build the reviewed citation key of one pinned passage.

    Args:
        passage: Pinned passage of a synthetic snapshot.

    Returns:
        The exact candidate key the scope admits.
    """
    return CitationScope(
        source_id=passage.snapshot_id,
        snapshot_id=passage.snapshot_id,
        version=1,
        span_start=passage.start,
        span_end=passage.end,
        facet=None,
    )


def _lesson_claim() -> str:
    """Return the claim the frozen lesson case pins for its one citation alternative.

    Returns:
        The claim sentence, which is fixture-authored and never written to an outcome.
    """
    return _case(LESSON_CASE).citation_alternatives[0].claim


def _lesson(
    case_id: str,
    version: int,
    *,
    objective_id: str,
    pack: PackRef,
    scope: InferenceScope | None = None,
) -> PlannedLesson:
    """Build one planned lesson from its frozen case and pack.

    Args:
        case_id: Frozen case identifier the lesson belongs to.
        version: Case version the lesson replays.
        objective_id: Objective the lesson teaches.
        pack: Exact pack version the lesson reads.
        scope: Reviewed allowlist the run must obey, or `None`.

    Returns:
        The planned lesson.
    """
    return PlannedLesson(
        case_id=case_id,
        case_version=version,
        objective_id=objective_id,
        pack=pack,
        scope=scope,
    )


def _standard_lessons(scope: InferenceScope | None) -> tuple[PlannedLesson, ...]:
    """Build the standard five-lesson run over the frozen packs.

    Args:
        scope: Reviewed allowlist the lesson case's generation must obey.

    Returns:
        One lesson per source decision: a freshly prepared ready pack, a reused pack version, the
        scoped lesson case, the limited pack and the blocked pack version.
    """
    return (
        _lesson(RESEARCH_CASE, 1, objective_id=OBJECTIVE_RETRY, pack=PackRef(PACK_READY, 1)),
        _lesson(REUSED_CASE, 1, objective_id=OBJECTIVE_RETRY, pack=PackRef(PACK_READY, 1)),
        _lesson(
            LESSON_CASE,
            1,
            objective_id=OBJECTIVE_RETRY,
            pack=PackRef(PACK_READY, 1),
            scope=scope,
        ),
        _lesson(LIMITED_CASE, 1, objective_id=OBJECTIVE_IDEMPOTENCY, pack=PackRef(PACK_LIMITED, 1)),
        _lesson(
            BLOCKED_CASE,
            1,
            objective_id=OBJECTIVE_RETRY,
            pack=PackRef(PACK_READY, BLOCKED_PACK_VERSION),
        ),
    )


def _standard_world(
    scope: InferenceScope | None,
    *,
    lesson_skill: str = MAPPED_SKILL,
    lesson_citations: Mapping[int, tuple[_Cite, ...]] | None = None,
) -> _World:
    """Build the pinned packs and proposals of the standard run.

    Args:
        scope: Reviewed allowlist the lesson case's generation must obey.
        lesson_skill: Skill target the lesson case proposes; the scope decides whether it is
            eligible.
        lesson_citations: Citations the lesson case proposes per case version, or `None` for the
            frozen primary alternative.

    Returns:
        The world both arrangements materialise.
    """
    retry = _evidence()
    limited = _limited_evidence()
    retry_passages = _retry_passages()
    limited_passages = _limited_passages()
    ready = _ready_pack(_pinned_text(_case(REUSED_CASE), "activity_id"))
    citations = {1: (_Cite(SPAN_PRIMARY),)} if lesson_citations is None else dict(lesson_citations)
    claim = _lesson_claim()
    proposal = _Proposal(
        requirement_id=REQUIREMENT_ID,
        requirement_version=REQUIREMENT_VERSION,
        skill_id=MAPPED_SKILL,
        claim=claim,
        citations=(_Cite(SPAN_PRIMARY),),
    )
    lesson_proposals = {
        (LESSON_CASE, version): _Proposal(
            requirement_id=REQUIREMENT_ID,
            requirement_version=REQUIREMENT_VERSION,
            skill_id=lesson_skill,
            claim=claim,
            citations=planned,
        )
        for version, planned in citations.items()
    }
    packs: dict[tuple[str, int], _PackFixture] = {
        (RESEARCH_CASE, 1): _PackFixture(
            pack=ready,
            decision=PackDecision.READY,
            research_queries=_pinned_queries(_case(RESEARCH_CASE)),
            passages=retry_passages,
            evidence=retry,
        ),
        (REUSED_CASE, 1): _PackFixture(
            pack=ready,
            decision=PackDecision.REUSED,
            research_queries=_pinned_queries(_case(REUSED_CASE)),
            passages=retry_passages,
            evidence=retry,
        ),
        (LIMITED_CASE, 1): _PackFixture(
            pack=_limited_pack(_pinned_text(_case(LIMITED_CASE), "activity_id")),
            decision=PackDecision.LIMITED,
            research_queries=_pinned_queries(_case(LIMITED_CASE)),
            passages=limited_passages,
            evidence=limited,
        ),
        (BLOCKED_CASE, 1): _PackFixture(
            pack=_blocked_pack(_pinned_text(_case(REUSED_CASE), "activity_id")),
            decision=PackDecision.BLOCKED,
            research_queries=0,
            passages=MappingProxyType({}),
            evidence=MappingProxyType({}),
        ),
    }
    for version in citations:
        packs[(LESSON_CASE, version)] = _PackFixture(
            pack=ready,
            decision=PackDecision.READY,
            research_queries=_case(LESSON_CASE).budget.max_queries,
            passages=retry_passages,
            evidence=retry,
        )
    proposals: dict[tuple[str, int], _Proposal] = {
        (RESEARCH_CASE, 1): proposal,
        (REUSED_CASE, 1): proposal,
        (LIMITED_CASE, 1): _Proposal(
            requirement_id=REQUIREMENT_ID,
            requirement_version=REQUIREMENT_VERSION,
            skill_id=MAPPED_SKILL,
            claim=CLAIM_IDEMPOTENCY,
            citations=(_Cite(SPAN_LIMITED_ONE),),
        ),
        **lesson_proposals,
    }
    return _World(packs=MappingProxyType(packs), proposals=MappingProxyType(proposals))


def _scope_refusal(
    scope: InferenceScope | None, fixture: _PackFixture, proposal: _Proposal
) -> str | None:
    """Return the closed reason the reviewed scope refuses one proposal, or `None`.

    Args:
        scope: Reviewed allowlist, or `None` when the case carries no scope.
        fixture: Pinned pack whose passages the proposal cites.
        proposal: Proposal the materialiser would generate.

    Returns:
        `scope_skill_not_permitted` for an ineligible or unpinned skill target,
        `scope_citation_not_permitted` for a passage outside the candidates, or `None` when the
        scope admits every reference.
    """
    if scope is None:
        return None
    if not scope.permits_skill(
        proposal.requirement_id, proposal.requirement_version, proposal.skill_id
    ):
        return "scope_skill_not_permitted"
    for cite in proposal.citations:
        if not scope.permits_citation(fixture.candidate(cite.span_id)):
            return "scope_citation_not_permitted"
    return None


def _run(
    lessons: Sequence[PlannedLesson],
    *,
    arrangement: Arrangement,
    materialiser: Materialise,
    execute: Execute = run_groups,
    group_size: int = MAX_GROUP_SIZE,
) -> LessonBenchmark:
    """Run one arm with a fresh fake clock behind every lesson timer.

    Args:
        lessons: Lessons the arm prepares, in any order.
        arrangement: Which arm to run.
        materialiser: Fixture materialiser the arm drives.
        execute: Executor driving the hand-over groups.
        group_size: Requested scheduled bound.

    Returns:
        The arm's benchmark.
    """
    return run_lesson_benchmark(
        lessons,
        arrangement=arrangement,
        materialise=materialiser,
        execute=execute,
        timer=lambda: PhaseTimer(FakeClock()),
        group_size=group_size,
    )


def _paired(
    lessons: Sequence[PlannedLesson], bench: LessonBenchmark
) -> tuple[tuple[PlannedLesson, LessonOutcome], ...]:
    """Pair each outcome with the planned lesson it belongs to.

    Args:
        lessons: Lessons the run was given, in any order.
        bench: The arm's benchmark.

    Returns:
        Pairs ordered by `(case_id, case_version)`, which is the order the harness documents.
    """
    ordered = sorted(lessons, key=lambda lesson: (lesson.case_id, lesson.case_version))
    return tuple(zip(ordered, bench.outcomes, strict=True))


def _outcome_for(
    lessons: Sequence[PlannedLesson], bench: LessonBenchmark, case_id: str, version: int = 1
) -> LessonOutcome:
    """Return the outcome of one planned lesson.

    Args:
        lessons: Lessons the run was given.
        bench: The arm's benchmark.
        case_id: Case identifier to select.
        version: Case version to select.

    Returns:
        The outcome the materialiser reported for that lesson.

    Raises:
        AssertionError: If the run reports no such lesson.
    """
    for lesson, outcome in _paired(lessons, bench):
        if (lesson.case_id, lesson.case_version) == (case_id, version):
            return outcome
    raise AssertionError(f"the run reports no outcome for {case_id} v{version}")


def _steps(materialiser: _FixtureMaterialiser, case_id: str, version: int = 1) -> tuple[str, ...]:
    """Return the ordered steps one materialiser call recorded.

    Args:
        materialiser: Materialiser whose trace is read.
        case_id: Case identifier to select.
        version: Case version to select.

    Returns:
        The step labels of that call, in the order they ran.

    Raises:
        AssertionError: If the materialiser was never called for that lesson.
    """
    for key, steps in materialiser.trace:
        if key == (case_id, version):
            return steps
    raise AssertionError(f"the materialiser was never called for {case_id} v{version}")


def _signature(
    lessons: Sequence[PlannedLesson], bench: LessonBenchmark
) -> tuple[tuple[str, str, bool, tuple[str, ...], tuple[str, ...], str | None, int], ...]:
    """Reduce one arm to the values both arrangements must agree on.

    Args:
        lessons: Lessons the run was given.
        bench: The arm's benchmark.

    Returns:
        One tuple per lesson of case, decision, delivery, citation keys, limitations, refusal and
        research spend, in the benchmark's documented order. Timings and the peak are excluded on
        purpose: an arrangement changes the grouping, never the lesson.
    """
    return tuple(
        (
            lesson.case_id,
            outcome.decision.value,
            outcome.delivered,
            outcome.citation_keys,
            outcome.limitations,
            outcome.refused_reason,
            outcome.research_queries,
        )
        for lesson, outcome in _paired(lessons, bench)
    )


def _imported_modules(path: Path) -> frozenset[str]:
    """Collect every module name one Python file imports.

    Args:
        path: File to parse; never imported or executed, only read.

    Returns:
        Absolute module names of `import` and `from ... import` statements.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return frozenset(modules)


def test_on_demand_and_scheduled_deliver_the_same_lessons_for_the_same_packs() -> None:
    """Both arrangements read the same packs and deliver the same lessons, keys and limits."""
    scope = _lesson_scope()
    lessons = _standard_lessons(scope)
    world = _standard_world(scope)
    on_demand = _run(
        lessons,
        arrangement=Arrangement.ON_DEMAND,
        materialiser=world.materialiser(Arrangement.ON_DEMAND),
    )
    scheduled = _run(
        lessons,
        arrangement=Arrangement.SCHEDULED,
        materialiser=world.materialiser(Arrangement.SCHEDULED),
    )

    assert _signature(lessons, on_demand) == _signature(lessons, scheduled)
    assert [outcome.case_id for outcome in scheduled.outcomes] == [
        lesson.case_id for lesson, _ in _paired(lessons, scheduled)
    ]
    assert [row.outcome for row in on_demand.rows] == [row.outcome for row in scheduled.rows]
    assert [row.case_id for row in scheduled.rows] == [
        outcome.case_id for outcome in scheduled.outcomes
    ]
    assert on_demand.peak_outstanding == 1
    assert scheduled.peak_outstanding == MAX_GROUP_SIZE
    assert on_demand.arrangement is Arrangement.ON_DEMAND
    assert scheduled.arrangement is Arrangement.SCHEDULED


def test_each_lesson_respects_the_pack_decision_before_generation() -> None:
    """Every lesson reads its pack decision first and never generates past a blocked one."""
    scope = _lesson_scope()
    lessons = _standard_lessons(scope)
    world = _standard_world(scope)
    expected = {
        RESEARCH_CASE: PackDecision.READY,
        REUSED_CASE: PackDecision.REUSED,
        LESSON_CASE: PackDecision.READY,
        LIMITED_CASE: PackDecision.LIMITED,
        BLOCKED_CASE: PackDecision.BLOCKED,
    }
    for arrangement in Arrangement:
        materialiser = world.materialiser(arrangement)
        bench = _run(lessons, arrangement=arrangement, materialiser=materialiser)
        for case_id, decision in expected.items():
            outcome = _outcome_for(lessons, bench, case_id)
            assert outcome.decision is decision
            assert outcome.arrangement is arrangement
            assert _steps(materialiser, case_id)[0] == "pack_decision"
            if decision is PackDecision.BLOCKED:
                assert outcome.delivered is False
                assert _steps(materialiser, case_id) == ("pack_decision",)
            else:
                assert outcome.delivered is True
                assert _steps(materialiser, case_id) == (
                    "pack_decision",
                    "scope",
                    "validating",
                    "delivered",
                )
        assert len([outcome for outcome in bench.outcomes if outcome.delivered]) == 4


def test_a_reused_ready_pack_acquires_nothing() -> None:
    """A stored pack version delivers its valid citations and spends no research query."""
    scope = _lesson_scope()
    lessons = _standard_lessons(scope)
    world = _standard_world(scope)
    assert _pinned_queries(_case(REUSED_CASE)) == 0
    for arrangement in Arrangement:
        bench = _run(lessons, arrangement=arrangement, materialiser=world.materialiser(arrangement))
        reused = _outcome_for(lessons, bench, REUSED_CASE)
        prepared = _outcome_for(lessons, bench, RESEARCH_CASE)

        assert reused.decision is PackDecision.REUSED
        assert reused.delivered is True
        assert reused.research_queries == 0
        assert reused.citation_keys
        assert reused.limitations == ()
        assert reused.refused_reason is None
        # The freshly prepared ready pack reports the queries its own frozen case pins, so a zero
        # on the reused lesson is a measured reuse rather than a missing count.
        assert prepared.research_queries == _pinned_queries(_case(RESEARCH_CASE)) > 0
        assert reused.citation_keys == prepared.citation_keys


def test_a_limited_pack_delivers_with_its_limitation_recorded() -> None:
    """A limited pack delivers only with its acceptance recorded, and never without it."""
    scope = _lesson_scope()
    lessons = _standard_lessons(scope)
    world = _standard_world(scope)
    for arrangement in Arrangement:
        bench = _run(lessons, arrangement=arrangement, materialiser=world.materialiser(arrangement))
        limited = _outcome_for(lessons, bench, LIMITED_CASE)
        row = next(row for row in bench.rows if row.case_id == LIMITED_CASE)

        assert limited.decision is PackDecision.LIMITED
        assert limited.delivered is True
        assert LIMITED_ACCEPTANCE_RECORDED in limited.limitations
        assert limited.citation_keys
        assert limited.research_queries == _pinned_queries(_case(LIMITED_CASE))
        assert row.outcome == "partial"

        refused = _run(
            lessons,
            arrangement=arrangement,
            materialiser=world.materialiser(arrangement, accept_limited=False),
        )
        withheld = _outcome_for(lessons, refused, LIMITED_CASE)
        assert withheld.decision is PackDecision.LIMITED
        assert withheld.delivered is False
        assert withheld.limitations == ()
        assert withheld.citation_keys == ()
        assert withheld.refused_reason == "limited_pack_not_accepted"


def test_a_blocked_pack_delivers_nothing_and_reports_blocked() -> None:
    """A blocked pack version delivers nothing, names no citation and stops before generation."""
    scope = _lesson_scope()
    lessons = _standard_lessons(scope)
    world = _standard_world(scope)
    for arrangement in Arrangement:
        materialiser = world.materialiser(arrangement)
        bench = _run(lessons, arrangement=arrangement, materialiser=materialiser)
        blocked = _outcome_for(lessons, bench, BLOCKED_CASE)
        row = next(row for row in bench.rows if row.case_id == BLOCKED_CASE)

        assert blocked.decision is PackDecision.BLOCKED
        assert blocked.delivered is False
        assert blocked.citation_keys == ()
        assert blocked.limitations == (BLOCKED_PACK_LIMITATION,)
        assert blocked.refused_reason is None
        assert blocked.research_queries == 0
        assert _steps(materialiser, BLOCKED_CASE) == ("pack_decision",)
        assert row.outcome == "failed"
        # The retired version is the same pack identifier at version 2, so the decision is per
        # pinned version and one blocked pack never stops the other lessons.
        assert lessons[-1].pack == PackRef(PACK_READY, BLOCKED_PACK_VERSION)
        assert len([outcome for outcome in bench.outcomes if outcome.delivered]) == 4


def test_an_ineligible_skill_target_is_refused_by_the_scope() -> None:
    """A skill the reviewed mapping does not admit is a closed refusal under both arms."""
    scope = _lesson_scope()
    assert scope.permits_skill(REQUIREMENT_ID, REQUIREMENT_VERSION, MAPPED_SKILL) is True
    assert scope.permits_skill(REQUIREMENT_ID, REQUIREMENT_VERSION, UNRELATED_SKILL) is False
    lessons = _standard_lessons(scope)
    world = _standard_world(scope, lesson_skill=UNRELATED_SKILL)
    for arrangement in Arrangement:
        materialiser = world.materialiser(arrangement)
        bench = _run(lessons, arrangement=arrangement, materialiser=materialiser)
        refused = _outcome_for(lessons, bench, LESSON_CASE)

        assert refused.delivered is False
        assert refused.refused_reason == "scope_skill_not_permitted"
        assert refused.citation_keys == ()
        assert "validating" not in _steps(materialiser, LESSON_CASE)
        # The other lessons still answer, so one refused proposal never aborts its group.
        assert len(bench.outcomes) == len(lessons)

    eligible = _standard_world(scope)
    control = _run(
        lessons,
        arrangement=Arrangement.SCHEDULED,
        materialiser=eligible.materialiser(Arrangement.SCHEDULED),
    )
    delivered = _outcome_for(lessons, control, LESSON_CASE)
    assert delivered.delivered is True
    assert delivered.refused_reason is None


def test_an_excluded_or_wrong_version_citation_fails_validation() -> None:
    """A wrong pack version fails the lesson validator; an excluded snapshot fails the scope."""
    scope = _lesson_scope()
    claim = _lesson_claim()
    wrong = _standard_world(
        scope, lesson_citations={1: (_Cite(SPAN_PRIMARY, pack_version=BLOCKED_PACK_VERSION),)}
    )
    lessons = (
        _lesson(
            LESSON_CASE, 1, objective_id=OBJECTIVE_RETRY, pack=PackRef(PACK_READY, 1), scope=scope
        ),
    )
    fixture = wrong.packs[(LESSON_CASE, 1)]
    bench = _run(
        lessons,
        arrangement=Arrangement.ON_DEMAND,
        materialiser=wrong.materialiser(Arrangement.ON_DEMAND),
    )
    refused = _outcome_for(lessons, bench, LESSON_CASE)

    assert refused.delivered is False
    assert refused.refused_reason == "citation_validation_failed"
    assert refused.citation_keys == ()
    # The refusal is the repository validator's own, and it names the check it failed.
    with pytest.raises(LessonCitationFailure) as failure:
        validate_lesson_citations(
            (fixture.citation(claim, _Cite(SPAN_PRIMARY, pack_version=BLOCKED_PACK_VERSION)),),
            claim_text=claim,
            pack=fixture.pack,
            passages=fixture.spans(),
            snapshots=fixture.snapshots(),
            source_texts=fixture.source_texts(),
        )
    assert failure.value.check is CitationCheck.PACK_VERSION

    excluded = _standard_world(scope, lesson_citations={1: (_Cite(SPAN_EXCLUDED),)})
    excluded_fixture = excluded.packs[(LESSON_CASE, 1)]
    candidate = excluded_fixture.candidate(SPAN_EXCLUDED)
    assert candidate.source_id == SNAPSHOT_EXCLUDED
    assert scope.permits_citation(candidate) is False
    # Another version of the same passage is another key, never a near match.
    assert (
        scope.permits_citation(
            CitationScope(
                source_id=candidate.source_id,
                snapshot_id=candidate.snapshot_id,
                version=candidate.version + 1,
                span_start=candidate.span_start,
                span_end=candidate.span_end,
                facet=candidate.facet,
            )
        )
        is False
    )
    excluded_bench = _run(
        lessons,
        arrangement=Arrangement.SCHEDULED,
        materialiser=excluded.materialiser(Arrangement.SCHEDULED),
    )
    withheld = _outcome_for(lessons, excluded_bench, LESSON_CASE)
    assert withheld.delivered is False
    assert withheld.refused_reason == "scope_citation_not_permitted"
    assert withheld.citation_keys == ()


def test_equivalent_evidence_keeps_the_same_supporting_citations() -> None:
    """Each acceptable passage is delivered with the citation it was validated with."""
    scope = _lesson_scope()
    alternatives = _frozen_alternatives(_case(LESSON_CASE))
    assert {span.span_id for span in alternatives} == {SPAN_PRIMARY, SPAN_SECONDARY}
    lessons = (
        _lesson(
            LESSON_CASE, 1, objective_id=OBJECTIVE_RETRY, pack=PackRef(PACK_READY, 1), scope=scope
        ),
        _lesson(
            LESSON_CASE, 2, objective_id=OBJECTIVE_RETRY, pack=PackRef(PACK_READY, 1), scope=scope
        ),
    )
    world = _standard_world(
        scope,
        lesson_citations={1: (_Cite(SPAN_PRIMARY),), 2: (_Cite(SPAN_SECONDARY),)},
    )
    primary = next(span for span in alternatives if span.span_id == SPAN_PRIMARY)
    secondary = next(span for span in alternatives if span.span_id == SPAN_SECONDARY)
    expected_primary = _key(primary)
    expected_secondary = _key(secondary)

    for arrangement in Arrangement:
        bench = _run(lessons, arrangement=arrangement, materialiser=world.materialiser(arrangement))
        first = _outcome_for(lessons, bench, LESSON_CASE, 1)
        second = _outcome_for(lessons, bench, LESSON_CASE, 2)

        assert first.delivered is True and second.delivered is True
        assert first.citation_keys == (expected_primary,)
        assert second.citation_keys == (expected_secondary,)
        assert first.citation_keys != second.citation_keys
        # Both keys are inside the reviewed candidates, so neither passage was substituted for an
        # unauthorised one and neither citation was resolved by position.
        assert scope.permits_citation(world.packs[(LESSON_CASE, 1)].candidate(SPAN_PRIMARY)) is True
        assert (
            scope.permits_citation(world.packs[(LESSON_CASE, 2)].candidate(SPAN_SECONDARY)) is True
        )


def test_the_scheduled_group_never_exceeds_its_bound() -> None:
    """A scheduled executor sees bounded groups and an on-demand one sees exactly one."""
    scope = _lesson_scope()
    lessons = _standard_lessons(scope)
    world = _standard_world(scope)
    scheduled = _RecordingExecutor()
    bench = _run(
        lessons,
        arrangement=Arrangement.SCHEDULED,
        materialiser=world.materialiser(Arrangement.SCHEDULED),
        execute=scheduled,
    )
    assert scheduled.sizes
    assert max(scheduled.sizes) <= MAX_GROUP_SIZE
    assert sum(scheduled.sizes) == len(lessons)
    assert bench.peak_outstanding == MAX_GROUP_SIZE

    on_demand = _RecordingExecutor()
    single = _run(
        lessons,
        arrangement=Arrangement.ON_DEMAND,
        materialiser=world.materialiser(Arrangement.ON_DEMAND),
        execute=on_demand,
    )
    assert on_demand.sizes == [1] * len(lessons)
    assert single.peak_outstanding == 1

    with pytest.raises(ValueError, match="group_size"):
        _run(
            lessons,
            arrangement=Arrangement.SCHEDULED,
            materialiser=world.materialiser(Arrangement.SCHEDULED),
            group_size=MAX_GROUP_SIZE + 1,
        )


def test_outcomes_are_sorted_and_identical_across_two_runs() -> None:
    """Plan order decides the outcome list, not the caller's order or the completion order."""
    scope = _lesson_scope()
    lessons = _standard_lessons(scope)
    world = _standard_world(scope)
    first = _run(
        lessons,
        arrangement=Arrangement.SCHEDULED,
        materialiser=world.materialiser(Arrangement.SCHEDULED),
    )
    second = _run(
        tuple(reversed(lessons)),
        arrangement=Arrangement.SCHEDULED,
        materialiser=world.materialiser(Arrangement.SCHEDULED),
        execute=_ReverseExecutor(),
    )

    assert first.outcomes == second.outcomes
    assert [(row.case_id, row.sample_index) for row in first.rows] == [
        (row.case_id, row.sample_index) for row in second.rows
    ]
    assert report_document(first.rows) == report_document(second.rows)
    keys = [
        (lesson.case_id, lesson.case_version)
        for lesson, _ in _paired(tuple(reversed(lessons)), second)
    ]
    assert keys == sorted(keys)
    assert [outcome.case_id for outcome in second.outcomes] == sorted(
        lesson.case_id for lesson in lessons
    )


def test_report_rows_are_scripted_unmeasured_and_carry_no_text_or_url() -> None:
    """Every row is scripted and unmeasured, and no row carries text, a locator or a credential."""
    scope = _lesson_scope()
    lessons = _standard_lessons(scope)
    world = _standard_world(scope)
    bench = _run(
        lessons,
        arrangement=Arrangement.SCHEDULED,
        materialiser=world.materialiser(Arrangement.SCHEDULED),
    )
    for index, row in enumerate(bench.rows):
        assert isinstance(row, ReportRow)
        assert row.scripted is True
        assert row.live_disposition == UNMEASURED
        assert row.unmeasured_reason == SCRIPTED_REASON
        assert row.transport == "buffered"
        assert row.timings.request_to_first_delta is None
        assert row.timings.validating is None
        assert row.timings.click_to_rendered is not None
        assert row.usage == UsageRecord()
        assert row.usage.spend_known is False
        assert row.counts == CountRecord()
        assert row.variant == Arrangement.SCHEDULED.value
        assert row.strategy == "two_task"
        assert row.sample_index == index
        assert row.case_version == 1
        assert set(row.to_dict()) == ROW_KEYS
        assert row.notes == ""

    serialised = json.dumps(report_document(bench.rows), ensure_ascii=False, sort_keys=True)
    for marker in (
        EXCERPT_MARKER,
        _lesson_claim(),
        CLAIM_IDEMPOTENCY,
        FACET_RETRY,
        FACET_IDEMPOTENCY_MISSING,
        "REL-01 section 2, Guidance",
        "evaluations/scenarios/i2-i4",
        "://",
        "www.",
        "@",
        "Bearer ",
        *CREDENTIAL_MARKERS,
    ):
        assert marker not in serialised
    assert len(cast("Sequence[object]", report_document(bench.rows)["rows"])) == len(lessons)


def _key(passage: _PinnedSpan) -> str:
    """Render the expected citation key of one pinned passage at claim start zero.

    Args:
        passage: Pinned passage the claim cites.

    Returns:
        The key the validator's accepted citation must render as, computed from the frozen span and
        the frozen claim length rather than from the harness's own helper.
    """
    return f"{passage.span_id}@{passage.snapshot_id}@1#0:{len(_lesson_claim())}"


def test_no_test_opens_a_socket() -> None:
    """Neither file imports a transport or credential reader, and the network guard stays active."""
    module_imports = _imported_modules(MODULE_PATH)
    assert not [name for name in module_imports if name.startswith(FORBIDDEN_IMPORT_PREFIXES)]
    test_imports = _imported_modules(TEST_PATH)
    assert not [name for name in test_imports if name.startswith(FORBIDDEN_IMPORT_PREFIXES)]
    assert not [name for name in module_imports if name.startswith("roleward.adapters")]
    assert not [name for name in test_imports if name.startswith("roleward.adapters")]

    module_source = MODULE_PATH.read_text(encoding="utf-8").lower()
    for marker in CREDENTIAL_MARKERS:
        assert marker not in module_source
    guard_source = CONFTEST_PATH.read_text(encoding="utf-8")
    assert "def network_guard" in guard_source
    assert "autouse=True" in guard_source
    assert "NetworkAccessBlocked" in guard_source
