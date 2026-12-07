"""INF-E03 invariants: serial and bounded-parallel fixture research under one aggregate budget.

INF-E03 compares two ways to acquire the same public research input: one reservation at a time, and
a bounded number held outstanding at once. The experiment is only meaningful if both arms obey one
aggregate budget, deduplicate before allocation, call the acquisition seam with public-safe terms
only, and produce the same supported passages and the same closed limitation labels. These tests
are the gate for those properties, and they are entirely offline: the suite's autouse guard stays
in force, every acquisition is the socket-free `FixtureTopicAcquisition` over a synthetic `.test`
corpus, and no test reads a credential.

What the eleven tests prove, and why each one matters:

* **The labelled case is the input.** The tasks are built from `learning-research-001`'s covered
  facets and run with that case's own query and byte budget, so the benchmark case is the registry
  case rather than an invented one, and only those public facet labels reach the port.
* **Private text never reaches the port.** A private payload, a payload with a non-public field, a
  private-shaped facet and a duck-typed query are each refused before an acquisition is called, and
  the refused text is never echoed.
* **One reservation per acquisition.** Two tasks with the same normalised query share one
  reservation, the second is reported `duplicate`, and it spends no query and no byte.
* **One aggregate budget.** The query cap stops allocation and reports the closed budget limitation;
  the byte cap limits a task without dropping it, and never keeps a passage that would fit.
* **The bound holds.** The serial arm peaks at one, the bounded arm peaks at its budget, and an
  executor that ignores the bound is refused instead of reporting an over-budget arm.
* **The answer does not depend on the arm.** Serial and bounded parallel produce equal supported
  passage keys and equal limitation labels for the same frozen inputs.
* **A failure stays a limitation.** A stalled source, a metadata-only source and a refused query
  each become a closed outcome, the other tasks still answer, and no provider text is echoed.
* **Order is the harness's.** Reversing the task list or the completion order changes nothing.
* **A row is scripted and empty of content.** Every report row is scripted, unmeasured, buffered,
  carries unknown usage and no prompt, excerpt, URL, credential or learner datum.
* **The boundary is static.** Neither the module under test nor this test module imports a
  transport, provider or credential reader; the only acquisition adapter either uses is the fixture
  one.
"""

from __future__ import annotations

import ast
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

import pytest

from roleward.adapters.topic_fixtures import FixtureSource, FixtureTopicAcquisition
from roleward.dev.fixtures import DEFAULT_EVALUATIONS_ROOT
from roleward.dev.inference_report import (
    UNMEASURED,
    UsageRecord,
    report_document,
)
from roleward.dev.inference_research import (
    MAX_RESERVATIONS,
    RESEARCH_CASE_ID,
    RESEARCH_CASE_VERSION,
    SERIAL_BOUND,
    Acquire,
    AcquisitionWork,
    Executor,
    ResearchBenchmark,
    ResearchBudget,
    ResearchReservation,
    ResearchTask,
    ResearchVariant,
    run_deterministic,
    run_research_benchmark,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.sources import SourceAccessState
from roleward.engine.ports.topic_research import (
    INVALID_QUERY_MESSAGE,
    PassageReuse,
    PublicTopicQuery,
    TopicDomain,
    TopicRefusal,
    TopicResearchError,
    TopicResearchRequest,
    TopicResult,
    build_public_query,
)
from roleward.engine.runtime.errors import ProviderFailure
from roleward.engine.runtime.topic_research import TopicUnresolvedReason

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
MODULE_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "dev" / "inference_research.py"

#: This test module, read by the same scan so its own imports are proved offline.
TEST_PATH: Final[Path] = Path(__file__).resolve()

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

#: The same rule for this test module, whose one permitted adapter import is checked separately.
TEST_FORBIDDEN_IMPORT_PREFIXES: Final[tuple[str, ...]] = tuple(
    prefix for prefix in FORBIDDEN_IMPORT_PREFIXES if prefix != "roleward.adapters"
)

#: The only adapter this module may use: the socket-free public-topic fixture transport.
PERMITTED_ADAPTER: Final[str] = "roleward.adapters.topic_fixtures"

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

#: Synthetic capture time of the locally built corpus, so no test reads a clock.
CAPTURED_AT: Final[datetime] = datetime(2026, 2, 3, 9, 30, tzinfo=UTC)

#: The sentence every open fixture excerpt quotes, and the full synthetic record text around it.
EXCERPT: Final[str] = (
    "A retry delay includes jitter so that a retry storm does not align its attempts."
)
RECORD_TEXT: Final[str] = f"{EXCERPT} A deadline bounds the whole retry sequence.\n"

#: UTF-8 size of the excerpt every supported synthetic facet pins.
EXCERPT_BYTES: Final[int] = len(EXCERPT.encode("utf-8"))

#: Two facet labels whose casefolded order fixes which one holds a shared reservation.
FACET_DEADLINE: Final[str] = "one absolute deadline bounds every retry"
FACET_RETRY: Final[str] = "retry delay includes jitter"

#: A public facet the corpus does not cover, so both arms must report the same limitation.
FACET_UNCOVERED: Final[str] = "synthetic uncovered facet"

#: Facet labels of the failure test: each one exercises a different closed limitation.
FACET_COVERED: Final[str] = "a covered facet"
FACET_METADATA: Final[str] = "a metadata only facet"
FACET_REFUSED: Final[str] = "a refused facet"
FACET_STALLED: Final[str] = "a stalled facet"

#: A label shaped like pasted private content: one long CV-style sentence.
PRIVATE_LABEL: Final[str] = (
    "Synthetic candidate works at a private employer and reports 12 years of production "
    "experience with distributed systems, Kubernetes and internal-only tooling"
)

#: Marker strings a row must never carry, chosen so a leak is unmistakable.
SOURCE_MARKER: Final[str] = "https://notes.example.test/facet-0"
CREDENTIAL_MARKER: Final[str] = "sk-test-0123456789"
LEARNER_MARKER: Final[str] = "learner@example.test"


class FakeClock:
    """Monotonic nanosecond clock that advances one millisecond per reading.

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


class RecordingAcquisition:
    """Acquisition double that records every public query the benchmark sends.

    Attributes:
        queries: The queries the run submitted, in submission order.
    """

    def __init__(self, inner: Acquire) -> None:
        """Store the acquisition every recorded query is answered with.

        Args:
            inner: Socket-free fixture acquisition the double delegates to.
        """
        self.queries: list[PublicTopicQuery] = []
        self._inner = inner

    def __call__(self, query: PublicTopicQuery) -> TopicResult:
        """Record one query and answer it with the delegated acquisition.

        Args:
            query: Public query the benchmark is about to acquire.

        Returns:
            The delegated result for that query.

        Raises:
            TopicResearchError: Whatever the delegated fixture acquisition refuses.
        """
        self.queries.append(query)
        return self._inner(query)


class _DuckQuery:
    """Stand-in for a query-shaped object that never passed `PublicTopicQuery`."""


@dataclass(frozen=True)
class _Signature:
    """The comparable part of one arm's outcome list, with no timing or peak.

    Attributes:
        outcomes: One `(facet, status, reason, passage keys, reservations)` tuple per task.
        queries: Acquisitions the arm spent.
        bytes_spent: Excerpt bytes the arm retained.
    """

    outcomes: tuple[tuple[str, str, str | None, tuple[str, ...], int], ...]
    queries: int
    bytes_spent: int


@pytest.fixture(scope="module")
def labelled_case() -> LearningCase:
    """Load the labelled registry case the benchmark reuses.

    Returns:
        `learning-research-001` at the version this harness pins, with its expectation attached.

    Raises:
        AssertionError: If the registry no longer holds that case at that version, because the
            experiment must then be re-pinned rather than silently measuring another input.
    """
    for case in load_learning_cases(DEFAULT_EVALUATIONS_ROOT):
        if case.case_id == RESEARCH_CASE_ID and case.version == RESEARCH_CASE_VERSION:
            return case
    raise AssertionError(f"{RESEARCH_CASE_ID} v{RESEARCH_CASE_VERSION} is not in the registry")


def _covered_facets(case: LearningCase) -> tuple[str, ...]:
    """Read the covered facets the labelled case's expectation pins.

    Args:
        case: Labelled research case.

    Returns:
        The facet labels the fixture expects the research stage to cover.

    Raises:
        AssertionError: If the case carries no expectation or the fact is not a non-empty sequence
            of text, because the benchmark input would then not be the labelled one.
    """
    expectation = case.expectation
    assert expectation is not None, "the labelled case must carry its expectation"
    raw = expectation.facts["covered_facets"]
    assert isinstance(raw, Sequence) and not isinstance(raw, str), "covered_facets is a sequence"
    facets = tuple(cast("Sequence[str]", raw))
    assert facets and all(isinstance(facet, str) and facet for facet in facets)
    return facets


def _budget(
    case: LearningCase,
    *,
    max_queries: int | None = None,
    max_bytes: int | None = None,
) -> ResearchBudget:
    """Build the run budget, defaulting to the labelled case's own caps.

    Args:
        case: Labelled research case whose budget the experiment reuses.
        max_queries: Override for the aggregate query cap, when a test narrows it.
        max_bytes: Override for the aggregate byte cap, when a test narrows it.

    Returns:
        The budget with the benchmark's reservation ceiling.
    """
    return ResearchBudget(
        max_queries=case.budget.max_queries if max_queries is None else max_queries,
        max_bytes=case.budget.max_bytes if max_bytes is None else max_bytes,
        max_reservations=MAX_RESERVATIONS,
    )


def _corpus(
    facets: Sequence[str],
    *,
    metadata_only: Sequence[str] = (),
) -> Mapping[str, tuple[FixtureSource, ...]]:
    """Build one synthetic source per facet, under the reserved `.test` TLD.

    Args:
        facets: Public facet labels to file a source under.
        metadata_only: Facets whose source may show no excerpt, so the answer is `INCOMPLETE`.

    Returns:
        A corpus the socket-free `FixtureTopicAcquisition` validates and answers from.
    """
    corpus: dict[str, tuple[FixtureSource, ...]] = {}
    for index, facet in enumerate(facets):
        hidden = facet in metadata_only
        corpus[facet] = (
            FixtureSource(
                title=f"Synthetic facet note {index}",
                publisher="Example Notes",
                url=f"https://notes.example.test/facet-{index}",
                domain=TopicDomain.BACKEND,
                topics=(facet,),
                summary="Synthetic coverage for one objective facet.",
                retrieved_at=CAPTURED_AT,
                version="1.0",
                locator="section 1",
                reuse=PassageReuse.METADATA_ONLY if hidden else PassageReuse.OPEN_LICENCE,
                access=SourceAccessState.AVAILABLE,
                text=None if hidden else RECORD_TEXT,
                excerpt_start=None if hidden else 0,
                excerpt_end=None if hidden else len(EXCERPT),
            ),
        )
    return corpus


def _fixture_acquire(corpus: Mapping[str, tuple[FixtureSource, ...]]) -> Acquire:
    """Wrap the socket-free fixture adapter as one-query acquisition.

    Args:
        corpus: Synthetic corpus the adapter validates once at construction.

    Returns:
        A callable that answers one public query with the fixture's own `TopicResult`.
    """
    adapter = FixtureTopicAcquisition(corpus)

    def acquire(query: PublicTopicQuery) -> TopicResult:
        """Answer one query from the frozen corpus.

        Args:
            query: Public query the benchmark sends.

        Returns:
            The adapter's single-topic result for that query.

        Raises:
            TopicResearchError: Whatever the adapter refuses for the batch it built.
        """
        return adapter.research(TopicResearchRequest(queries=(query,))).results[0]

    return acquire


def _tasks(facets: Sequence[str]) -> tuple[ResearchTask, ...]:
    """Build one benchmark task per facet, with a public-safe query.

    Args:
        facets: Allowed public facet labels.

    Returns:
        Tasks whose queries were built by the port's own factory, one per facet.
    """
    return tuple(
        ResearchTask(
            query=build_public_query({"topic": facet, "domain": TopicDomain.BACKEND}),
            facet=facet,
        )
        for facet in facets
    )


def _run(
    tasks: Sequence[ResearchTask],
    *,
    acquire: Acquire,
    budget: ResearchBudget,
    variant: ResearchVariant,
    execute: Executor = run_deterministic,
) -> ResearchBenchmark:
    """Run one arm with a fresh fake clock.

    Args:
        tasks: Tasks the arm acquires, in any order.
        acquire: Socket-free acquisition the harness sends queries to.
        budget: Aggregate budget shared by both arms.
        variant: Which arm to run.
        execute: Executor driving the reservations; the deterministic default unless a test
            substitutes one.

    Returns:
        The arm's benchmark.
    """
    return run_research_benchmark(
        tasks,
        budget=budget,
        variant=variant,
        acquire=acquire,
        execute=execute,
        clock=FakeClock(),
    )


def _signature(bench: ResearchBenchmark) -> _Signature:
    """Reduce one arm to the values both arms must agree on.

    Args:
        bench: One arm's benchmark.

    Returns:
        The outcome tuples in order, the queries spent and the bytes retained; no timing, no peak.
    """
    return _Signature(
        outcomes=tuple(
            (
                outcome.task_facet,
                outcome.status,
                None if outcome.reason is None else outcome.reason.value,
                outcome.passage_keys,
                outcome.reservations_spent,
            )
            for outcome in bench.outcomes
        ),
        queries=bench.queries_spent,
        bytes_spent=bench.bytes_spent,
    )


def _imported_modules(path: Path) -> frozenset[str]:
    """Collect every module name one Python file imports.

    Args:
        path: File to parse; never imported or executed, only read.

    Returns:
        Absolute module names of `import` and `from ... import` statements, including relative-free
        first-party names.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return frozenset(modules)


def test_only_allowed_facets_reach_the_acquisition_port(labelled_case: LearningCase) -> None:
    """The port sees exactly the public queries built from the labelled case's covered facets."""
    facets = _covered_facets(labelled_case)
    recording = RecordingAcquisition(_fixture_acquire(_corpus(facets)))
    bench = _run(
        _tasks(facets),
        acquire=recording,
        budget=_budget(labelled_case),
        variant=ResearchVariant.SERIAL,
    )

    expected = {task.query for task in _tasks(facets)}
    assert set(recording.queries) == expected
    assert [query.topic for query in recording.queries] == sorted(facets, key=str.casefold)
    for query in recording.queries:
        assert type(query) is PublicTopicQuery
        assert query.topic in facets
    assert [outcome.status for outcome in bench.outcomes] == ["supported"] * len(facets)
    assert [outcome.task_facet for outcome in bench.outcomes] == sorted(facets, key=str.casefold)


def test_a_private_or_disallowed_label_is_refused_before_the_port_is_called(
    labelled_case: LearningCase,
) -> None:
    """Private payloads, private facets and duck-typed queries never reach the acquisition."""
    recording = RecordingAcquisition(_fixture_acquire(_corpus(())))
    facets = _covered_facets(labelled_case)

    for payload in (
        {"topic": PRIVATE_LABEL},
        {"topic": facets[0], "cv_excerpt": PRIVATE_LABEL},
    ):
        with pytest.raises(TopicResearchError) as refused:
            build_public_query(payload)
        assert refused.value.kind is TopicRefusal.PRIVATE_QUERY
        assert PRIVATE_LABEL not in str(refused.value)
        assert PRIVATE_LABEL not in repr(refused.value.details)

    with pytest.raises(TopicResearchError) as refused_task:
        ResearchTask(query=build_public_query({"topic": facets[0]}), facet=PRIVATE_LABEL)
    assert refused_task.value.kind is TopicRefusal.PRIVATE_QUERY
    assert PRIVATE_LABEL not in str(refused_task.value)

    # A task whose constructor was bypassed is still refused at the benchmark boundary, so the
    # guard is the harness's own rule and not only the value object's.
    tampered_facet = _tasks((facets[0],))[0]
    object.__setattr__(tampered_facet, "facet", PRIVATE_LABEL)
    with pytest.raises(TopicResearchError) as refused_run:
        _run(
            (tampered_facet,),
            acquire=recording,
            budget=_budget(labelled_case),
            variant=ResearchVariant.SERIAL,
        )
    assert refused_run.value.kind is TopicRefusal.PRIVATE_QUERY
    assert PRIVATE_LABEL not in str(refused_run.value)

    tampered_query = _tasks((facets[0],))[0]
    object.__setattr__(tampered_query, "query", cast(PublicTopicQuery, _DuckQuery()))
    with pytest.raises(TopicResearchError) as refused_query:
        _run(
            (tampered_query,),
            acquire=recording,
            budget=_budget(labelled_case),
            variant=ResearchVariant.SERIAL,
        )
    assert refused_query.value.kind is TopicRefusal.PRIVATE_QUERY
    assert recording.queries == []


def test_duplicate_queries_share_one_reservation_and_report_duplicate(
    labelled_case: LearningCase,
) -> None:
    """Two tasks with one query make one acquisition and one duplicate outcome."""
    facets = (FACET_RETRY, FACET_DEADLINE)
    recording = RecordingAcquisition(_fixture_acquire(_corpus(facets)))
    shared = build_public_query({"topic": FACET_RETRY, "domain": TopicDomain.BACKEND})
    tasks = (
        ResearchTask(query=shared, facet=FACET_RETRY),
        ResearchTask(query=shared, facet=FACET_DEADLINE),
    )

    bench = _run(
        tasks,
        acquire=recording,
        budget=_budget(labelled_case),
        variant=ResearchVariant.BOUNDED_PARALLEL,
    )

    assert recording.queries == [shared]
    assert bench.queries_spent == 1
    assert bench.bytes_spent == EXCERPT_BYTES
    by_facet = {outcome.task_facet: outcome for outcome in bench.outcomes}
    assert by_facet[FACET_DEADLINE].status == "supported"
    duplicate = by_facet[FACET_RETRY]
    assert duplicate.status == "duplicate"
    assert duplicate.reason is None
    assert duplicate.passage_keys == ()
    assert duplicate.reservations_spent == 0
    assert len(bench.rows) == 2


def test_the_aggregate_query_budget_stops_allocation_and_reports_limited(
    labelled_case: LearningCase,
) -> None:
    """A task past the aggregate query cap is reported, with the closed budget limitation."""
    facets = _covered_facets(labelled_case)
    recording = RecordingAcquisition(_fixture_acquire(_corpus(facets)))
    bench = _run(
        _tasks(facets),
        acquire=recording,
        budget=_budget(labelled_case, max_queries=2),
        variant=ResearchVariant.BOUNDED_PARALLEL,
    )

    assert len(recording.queries) == 2
    assert bench.queries_spent == 2
    assert [outcome.status for outcome in bench.outcomes] == [
        "supported",
        "supported",
        "not_attempted",
    ]
    unadmitted = bench.outcomes[-1]
    assert unadmitted.reason is TopicUnresolvedReason.BUDGET_EXHAUSTED
    assert unadmitted.passage_keys == ()
    assert unadmitted.reservations_spent == 0
    assert len(bench.rows) == len(facets)


def test_the_aggregate_byte_budget_limits_a_task_without_dropping_it(
    labelled_case: LearningCase,
) -> None:
    """The byte cap withholds a whole result instead of keeping the passages that happen to fit."""
    facets = _covered_facets(labelled_case)
    recording = RecordingAcquisition(_fixture_acquire(_corpus(facets)))
    bench = _run(
        _tasks(facets),
        acquire=recording,
        budget=_budget(labelled_case, max_bytes=EXCERPT_BYTES + 1),
        variant=ResearchVariant.SERIAL,
    )

    assert len(recording.queries) == len(facets)
    assert [outcome.status for outcome in bench.outcomes] == ["supported", "limited", "limited"]
    assert bench.outcomes[0].passage_keys
    for withheld in bench.outcomes[1:]:
        assert withheld.reason is TopicUnresolvedReason.BUDGET_EXHAUSTED
        assert withheld.passage_keys == ()
        assert withheld.reservations_spent == 1
    assert bench.bytes_spent == EXCERPT_BYTES
    assert len(bench.rows) == len(facets)


def test_bounded_parallel_never_exceeds_its_reservation_bound(
    labelled_case: LearningCase,
) -> None:
    """The serial arm peaks at one, the bounded arm at two, and an unbounded executor is refused."""
    facets = _covered_facets(labelled_case)
    serial = _run(
        _tasks(facets),
        acquire=_fixture_acquire(_corpus(facets)),
        budget=_budget(labelled_case),
        variant=ResearchVariant.SERIAL,
    )
    parallel = _run(
        _tasks(facets),
        acquire=_fixture_acquire(_corpus(facets)),
        budget=_budget(labelled_case),
        variant=ResearchVariant.BOUNDED_PARALLEL,
    )

    assert SERIAL_BOUND == 1
    assert serial.peak_outstanding == SERIAL_BOUND
    assert MAX_RESERVATIONS == 2
    assert parallel.peak_outstanding == MAX_RESERVATIONS
    assert parallel.peak_outstanding <= MAX_RESERVATIONS

    def unbounded(
        work: Sequence[AcquisitionWork],
        _bound: int,
    ) -> tuple[TopicResult | None, ...]:
        """Admit every reservation at once, ignoring the bound the harness gave it.

        Args:
            work: Reservations the harness allocated.
            _bound: Bound the executor deliberately ignores.

        Returns:
            One answer per reservation, if the run were allowed to proceed.

        Raises:
            ValueError: From the harness ledger once an admission crosses the bound.
        """
        for item in work:
            if isinstance(item, ResearchReservation):
                item.reserve()
        return tuple(item() for item in work)

    recording = RecordingAcquisition(_fixture_acquire(_corpus(facets)))
    with pytest.raises(ValueError) as refused:
        _run(
            _tasks(facets),
            acquire=recording,
            budget=_budget(labelled_case),
            variant=ResearchVariant.BOUNDED_PARALLEL,
            execute=unbounded,
        )
    assert "bound" in str(refused.value)
    assert recording.queries == []

    with pytest.raises(ValueError):
        ResearchBudget(
            max_queries=len(facets),
            max_bytes=EXCERPT_BYTES,
            max_reservations=MAX_RESERVATIONS + 1,
        )


def test_serial_and_bounded_parallel_support_the_same_passages_and_limitations(
    labelled_case: LearningCase,
) -> None:
    """Both arms agree on supported keys, limitation labels, queries spent and bytes retained."""
    facets = (*_covered_facets(labelled_case), FACET_UNCOVERED)
    corpus = _corpus(_covered_facets(labelled_case))
    tasks = _tasks(facets)
    serial = _run(
        tasks,
        acquire=_fixture_acquire(corpus),
        budget=_budget(labelled_case),
        variant=ResearchVariant.SERIAL,
    )
    parallel = _run(
        tasks,
        acquire=_fixture_acquire(corpus),
        budget=_budget(labelled_case),
        variant=ResearchVariant.BOUNDED_PARALLEL,
    )

    assert _signature(serial) == _signature(parallel)
    assert [outcome.status for outcome in serial.outcomes] == [
        "supported",
        "supported",
        "supported",
        "limited",
    ]
    assert serial.outcomes[-1].reason is TopicUnresolvedReason.NO_PERMITTED_SOURCE
    assert serial.queries_spent == parallel.queries_spent == len(facets)
    assert serial.bytes_spent == parallel.bytes_spent == EXCERPT_BYTES * 3
    assert serial.peak_outstanding == SERIAL_BOUND
    assert parallel.peak_outstanding == MAX_RESERVATIONS


def test_a_stalled_or_blocked_source_reports_a_closed_limitation(
    labelled_case: LearningCase,
) -> None:
    """A metadata-only, stalled or refused source becomes a closed outcome, not an exception."""
    facets = (FACET_STALLED, FACET_REFUSED, FACET_METADATA, FACET_COVERED)
    corpus = _corpus((FACET_METADATA, FACET_COVERED), metadata_only=(FACET_METADATA,))
    fixture = _fixture_acquire(corpus)

    def acquire(query: PublicTopicQuery) -> TopicResult:
        """Answer each facet with its scripted coverage, stall or refusal.

        Args:
            query: Public query the benchmark sends.

        Returns:
            The fixture answer for the covered and metadata-only facets.

        Raises:
            ProviderFailure: For the stalled facet, as an unavailable source would.
            TopicResearchError: For the refused facet, as the port would for an unusable query.
        """
        if query.topic == FACET_STALLED:
            raise ProviderFailure(
                ErrorCode.SOURCE_UNAVAILABLE,
                "the synthetic source did not answer in time",
                retryable=True,
            )
        if query.topic == FACET_REFUSED:
            raise TopicResearchError(
                TopicRefusal.INVALID_QUERY,
                INVALID_QUERY_MESSAGE,
                details={"field": "topic"},
            )
        return fixture(query)

    bench = _run(
        _tasks(facets),
        acquire=acquire,
        budget=_budget(labelled_case),
        variant=ResearchVariant.SERIAL,
    )

    assert [outcome.status for outcome in bench.outcomes] == [
        "supported",
        "limited",
        "blocked",
        "limited",
    ]
    assert bench.outcomes[1].reason is TopicUnresolvedReason.NO_PERMITTED_EXCERPT
    assert bench.outcomes[2].reason is TopicUnresolvedReason.INVALID_QUERY
    assert bench.outcomes[3].reason is TopicUnresolvedReason.ADAPTER_FAILURE
    # The metadata-only source still pins its metadata key; a refusal or a stall pins nothing, and
    # no key ever quotes the passage text.
    assert bench.outcomes[1].passage_keys == ("synthetic facet note 0@1.0",)
    assert bench.outcomes[2].passage_keys == ()
    assert bench.outcomes[3].passage_keys == ()
    assert all(EXCERPT not in key for outcome in bench.outcomes for key in outcome.passage_keys)
    assert "did not answer in time" not in repr(bench.outcomes)
    assert [row.outcome for row in bench.rows] == ["complete", "partial", "failed", "partial"]
    assert len(bench.rows) == len(facets)


def test_outcomes_are_sorted_deterministically_regardless_of_completion_order(
    labelled_case: LearningCase,
) -> None:
    """Reversing the tasks or the completion order leaves the outcome list identical."""
    facets = (*_covered_facets(labelled_case), FACET_UNCOVERED)
    corpus = _corpus(_covered_facets(labelled_case))
    tasks = _tasks(facets)

    def reverse_waves(
        work: Sequence[AcquisitionWork],
        bound: int,
    ) -> tuple[TopicResult | None, ...]:
        """Run each wave in reverse call order and reassemble answers positionally.

        Args:
            work: Reservations the harness allocated, in allocation order.
            bound: Most reservations one wave may admit.

        Returns:
            One answer per reservation, in reservation order, whatever order they ran in.
        """
        pending = list(enumerate(work))
        answers: list[TopicResult | None] = [None] * len(work)
        while pending:
            wave = pending[:bound]
            pending = pending[bound:]
            for _, item in wave:
                if isinstance(item, ResearchReservation):
                    item.reserve()
            for index, item in reversed(wave):
                answers[index] = item()
        return tuple(answers)

    forward = _run(
        tasks,
        acquire=_fixture_acquire(corpus),
        budget=_budget(labelled_case),
        variant=ResearchVariant.BOUNDED_PARALLEL,
    )
    reordered = _run(
        tuple(reversed(tasks)),
        acquire=_fixture_acquire(corpus),
        budget=_budget(labelled_case),
        variant=ResearchVariant.BOUNDED_PARALLEL,
    )
    reversed_completion = _run(
        tasks,
        acquire=_fixture_acquire(corpus),
        budget=_budget(labelled_case),
        variant=ResearchVariant.BOUNDED_PARALLEL,
        execute=reverse_waves,
    )

    assert _signature(forward) == _signature(reordered) == _signature(reversed_completion)
    assert [outcome.task_facet for outcome in forward.outcomes] == sorted(facets, key=str.casefold)


def test_report_rows_are_scripted_unmeasured_and_carry_no_text_url_or_credential(
    labelled_case: LearningCase,
) -> None:
    """Every row is scripted and unmeasured, and the document carries no content or credential."""
    facets = _covered_facets(labelled_case)
    bench = _run(
        _tasks(facets),
        acquire=_fixture_acquire(_corpus(facets)),
        budget=_budget(labelled_case),
        variant=ResearchVariant.BOUNDED_PARALLEL,
    )

    for index, row in enumerate(bench.rows):
        assert row.scripted is True
        assert row.live_disposition == UNMEASURED
        assert row.unmeasured_reason == "scripted_replay"
        assert row.transport == "buffered"
        assert row.timings.request_to_first_delta is None
        assert row.timings.click_to_rendered is not None
        assert row.usage == UsageRecord()
        assert row.usage.spend_known is False
        assert row.case_id == RESEARCH_CASE_ID
        assert row.case_version == RESEARCH_CASE_VERSION
        assert row.sample_index == index
        assert row.variant == ResearchVariant.BOUNDED_PARALLEL.value
        assert row.strategy == "two_task"
        assert set(row.to_dict()) == ROW_KEYS
        assert row.notes == ""

    document = report_document(bench.rows)
    serialised = json.dumps(document, ensure_ascii=False, sort_keys=True)
    for marker in (
        EXCERPT,
        SOURCE_MARKER,
        CREDENTIAL_MARKER,
        LEARNER_MARKER,
        "Bearer ",
        facets[0],
    ):
        assert marker not in serialised
    assert json.dumps(report_document(bench.rows), ensure_ascii=False, sort_keys=True) == serialised
    assert len(cast("Sequence[object]", document["rows"])) == len(facets)


def test_no_test_opens_a_socket_or_reads_a_credential() -> None:
    """Neither file imports a transport or credential reader, and only the fixture adapter."""
    module_imports = _imported_modules(MODULE_PATH)
    assert not [name for name in module_imports if name.startswith(FORBIDDEN_IMPORT_PREFIXES)]

    test_imports = _imported_modules(TEST_PATH)
    assert not [name for name in test_imports if name.startswith(TEST_FORBIDDEN_IMPORT_PREFIXES)]
    assert {name for name in test_imports if name.startswith("roleward.adapters")} == {
        PERMITTED_ADAPTER
    }

    source = MODULE_PATH.read_text(encoding="utf-8").lower()
    for marker in CREDENTIAL_MARKERS:
        assert marker not in source
