"""Invariants of bounded fixture topic research and review-only extraction (I1-21).

The card has three halves and these tests are the gate for all three.

**Canonical lookup happens first.** A topic that names a reviewed surface reuses approved knowledge
and runs no acquisition at all, even when the frozen corpus would answer the same label; a shared
surface defers with its shortlist and rationale; only an unknown, public-safe topic reaches the
passage port. The order is recorded, not assumed: the catalog and the adapter write into one trace,
so a run that researched before it looked up would fail.

**Only public data crosses the port, and every cap holds.** The port's own factory builds each
query from an allowlisted payload, so a private field or a label shaped like private content is
refused before anything is sent and never echoed back; a metadata-only or inaccessible source keeps
its metadata and shows no excerpt; the topic, query, source and excerpt-byte budgets are enforced
with the port before it is called, and a topic over budget is reported rather than dropped.

**Proposals are review-only and cite exact spans.** Each proposal carries the pinned passage, its
version, locator and half-open code-point offsets, and a definition proposal exists only when the
source itself states one. Nothing is written: a seeded catalog is byte-identical afterwards, every
statement a run issues is a read, and the module imports no transport, provider or API.

The tests are offline and synthetic: a migrated SQLite copy per test, the committed seed document,
the shipped `.test` corpus and locally built corpora. The suite's autouse network guard stays in
force and no test opens a socket, calls a provider or reads a credential.
"""

from __future__ import annotations

import ast
import dataclasses
import socket
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Final

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine
from sqlalchemy import event as sa_event

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.adapters.persistence.sqlite.metadata import CANONICAL_ALIASES, CANONICAL_ENTRIES
from roleward.adapters.topic_fixtures import (
    ASYNC_OPEN_EXCERPT,
    FIXTURE_RETRIEVED_AT,
    FIXTURE_TOPIC_ASYNC,
    FIXTURE_TOPIC_SHADERS,
    FixtureSource,
    FixtureTopicAcquisition,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.sources import SourceAccessState
from roleward.engine.ports.knowledge_catalog import CatalogClaims, KnowledgeCatalog
from roleward.engine.ports.topic_research import (
    MAX_PASSAGE_BYTES,
    MAX_QUERIES_PER_TOPIC,
    MAX_TOPICS_PER_RUN,
    PUBLIC_QUERY_FIELDS,
    PassageReuse,
    PublicTopicQuery,
    TopicAcquisition,
    TopicDomain,
    TopicRefusal,
    TopicResearchError,
    TopicResearchRequest,
    TopicResearchResult,
    TopicResearchUsage,
    TopicResult,
    TopicStatus,
    passage_order_key,
)
from roleward.engine.runtime.entity_resolver import ResolutionOutcome
from roleward.engine.runtime.errors import ProviderFailure, ValidationFailure
from roleward.engine.runtime.topic_research import (
    EXTRACT_KNOWLEDGE,
    RESEARCH_TOPIC,
    WITHHELD_TOPIC_LABEL,
    CandidateKind,
    KnowledgeExtraction,
    KnowledgeProposal,
    PassageSpan,
    ProposalKind,
    RequestedTopic,
    TopicOutcome,
    TopicOutcomeKind,
    TopicResearchReport,
    TopicUnresolvedReason,
    extract_knowledge,
    research_topic,
)

#: Backend root, resolved from this file so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: Module under test, read by the import scan.
MODULE_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "engine" / "runtime" / "topic_research.py"

#: Modules the runtime may not import: a transport, a provider, an API or a gateway.
#:
#: The card requires that a research run makes no provider call and opens no socket, so the one
#: place that can break that quietly is an import.
FORBIDDEN_IMPORT_PREFIXES: Final[tuple[str, ...]] = (
    "socket",
    "ssl",
    "http",
    "urllib.request",
    "httpx",
    "requests",
    "aiohttp",
    "asyncio",
    "openai",
    "anthropic",
    "roleward.adapters.llm",
    "roleward.api",
    "roleward.engine.ports.model_gateway",
    "roleward.engine.ports.source_acquisition",
    "roleward.engine.runtime.facade",
)

#: Reviewed surface the resolver must reuse, and its stable canonical identifier.
KNOWN_TOPIC: Final[str] = "Game loop timing"
KNOWN_CANONICAL_ID: Final[str] = "skill:game-loop-timing"

#: Shared reviewed surface the resolver must defer, with the owners the seed gives it.
AMBIGUOUS_TOPIC: Final[str] = "DI"
DI_OWNERS: Final[tuple[str, ...]] = (
    "skill:aspnet-core-dependency-injection",
    "skill:dependency-injection",
)

#: Unknown public topic the shipped corpus answers with two permitted passages.
UNKNOWN_TOPIC: Final[str] = FIXTURE_TOPIC_ASYNC

#: Unknown public topic the shipped corpus answers only with metadata-only material.
METADATA_TOPIC: Final[str] = FIXTURE_TOPIC_SHADERS

#: Unknown public topic the shipped corpus does not cover at all.
MISSING_TOPIC: Final[str] = "Rust trait objects"

#: A topic label shaped like pasted private content: one long CV-style sentence.
PRIVATE_LABEL: Final[str] = (
    "Synthetic candidate works at a private employer and reports 12 years of production "
    "experience with distributed systems, Kubernetes and internal-only tooling"
)

#: Field names a query payload may never carry (LK-06).
PRIVATE_FIELDS: Final[tuple[str, ...]] = (
    "candidate_name",
    "cv_excerpt",
    "employer",
    "learner_note",
)

#: Synthetic topic the locally built corpus files a definition under.
DEFINED_TOPIC: Final[str] = "Cooperative cancellation"

#: The sentence that states what `DEFINED_TOPIC` means.
DEFINITION_SENTENCE: Final[str] = (
    "Cooperative cancellation means a task stops only where it awaits or checks."
)

#: Text of the locally built passage, definition first and an unrelated sentence second.
DEFINED_TEXT: Final[str] = (
    f"{DEFINITION_SENTENCE} A shield keeps shielded work running past a cancelled parent.\n"
)

#: Synthetic topic whose passage says something about it without stating what it means.
UNDEFINED_TOPIC: Final[str] = "Synthetic frame pacing"

#: Text of the undefined passage: descriptive, never definitional.
UNDEFINED_TEXT: Final[str] = (
    "Fixed-step simulation keeps the simulation stable when the rate varies.\n"
)

#: Four synthetic labels for the run budget, in request order.
BUDGET_TOPICS: Final[tuple[str, ...]] = (
    "Synthetic topic alpha",
    "Synthetic topic beta",
    "Synthetic topic gamma",
    "Synthetic topic delta",
)


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Yield one engine over this test's private copy of the migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The engine; it is disposed afterwards so the file and its WAL sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        yield created
    finally:
        created.dispose()


@pytest.fixture()
def seeded(engine: Engine) -> SqliteKnowledgeCatalog:
    """Seed the committed catalog once and return the adapter over it.

    Args:
        engine: Migrated engine this test owns.

    Returns:
        The adapter, with the reviewed catalog version stored under a fixed clock.
    """
    catalog = SqliteKnowledgeCatalog(engine, clock=lambda: FIXTURE_RETRIEVED_AT)
    catalog.seed_committed_catalog()
    return catalog


class RecordingAcquisition:
    """`TopicAcquisition` double that records every batch it is asked about.

    Attributes:
        requests: The batches the run submitted, in submission order.
        trace: Optional shared trace the double appends `research` to, so a test can prove the
            catalog was read before the port.
    """

    def __init__(
        self,
        *,
        backend: TopicAcquisition | None = None,
        result: TopicResearchResult | None = None,
        error: Exception | None = None,
        trace: list[str] | None = None,
    ) -> None:
        """Store what the double answers with.

        Args:
            backend: Real adapter the double delegates to, so a recording run answers honestly.
            result: Fixed result to return instead of delegating.
            error: Exception to raise instead of answering.
            trace: Optional shared ordering trace.
        """
        self.requests: list[TopicResearchRequest] = []
        self.trace = trace
        self._backend = backend
        self._result = result
        self._error = error

    def research(self, request: TopicResearchRequest, /) -> TopicResearchResult:
        """Record the batch and answer or raise exactly what the double was built with.

        Args:
            request: Public batch the run submitted.

        Returns:
            The configured result, or the delegated adapter's result.

        Raises:
            Exception: The configured error, when the double was built with one.
        """
        self.requests.append(request)
        if self.trace is not None:
            self.trace.append("research")
        if self._error is not None:
            raise self._error
        if self._result is not None:
            return self._result
        if self._backend is None:
            raise AssertionError("the acquisition double was built without a result or backend")
        return self._backend.research(request)


class TracingCatalog:
    """`KnowledgeCatalog` double that delegates to a real catalog and records each look-up.

    Attributes:
        trace: Optional shared trace the double appends `lookup` to.
    """

    def __init__(self, inner: KnowledgeCatalog, trace: list[str] | None = None) -> None:
        """Wrap one read-only catalog.

        Args:
            inner: Catalog the look-ups are delegated to.
            trace: Optional shared ordering trace.
        """
        self._inner = inner
        self.trace = trace
        self.lookups = 0

    def current_version(self) -> int | None:
        """Return the wrapped catalog's current reviewed version.

        Returns:
            The version the run resolves against.
        """
        return self._inner.current_version()

    def claims_for_keys(self, keys: Sequence[str]) -> CatalogClaims:
        """Record one look-up and delegate it.

        Args:
            keys: Normalised lookup keys.

        Returns:
            The wrapped catalog's claims.
        """
        self.lookups += 1
        if self.trace is not None:
            self.trace.append("lookup")
        return self._inner.claims_for_keys(keys)


def _record(
    *,
    label: str,
    title: str,
    slug: str,
    domain: TopicDomain = TopicDomain.BACKEND,
    summary: str = "Synthetic summary of one synthetic topic.",
    version: str = "2026.01",
    locator: str = "section 1",
    reuse: PassageReuse = PassageReuse.OPEN_LICENCE,
    access: SourceAccessState = SourceAccessState.AVAILABLE,
    text: str | None = None,
    excerpt: str | None = None,
) -> FixtureSource:
    """Build one synthetic corpus record filed under one topic.

    Args:
        label: Public topic label the record answers; must already be normalised.
        title: Human-readable title of the synthetic version.
        slug: URL path segment, so two records of one topic never share a locator.
        domain: Fixture family the record belongs to.
        summary: Public metadata the lexical match may read.
        version: Version the record pins.
        locator: Section locator of the passage.
        reuse: Rights the record declares.
        access: Whether the record could be read.
        text: Full synthetic passage text, or `None`.
        excerpt: Exact cited slice of `text`, or `None` when no excerpt may be shown.

    Returns:
        The corpus record, with the code-point span of `excerpt` measured in `text`.
    """
    start: int | None = None
    end: int | None = None
    if text is not None and excerpt is not None:
        start = text.index(excerpt)
        end = start + len(excerpt)
    return FixtureSource(
        title=title,
        publisher="Example Docs",
        url=f"https://docs.example.test/{slug}",
        domain=domain,
        topics=(label,),
        summary=summary,
        retrieved_at=FIXTURE_RETRIEVED_AT,
        version=version,
        locator=locator,
        reuse=reuse,
        access=access,
        text=text,
        excerpt_start=start,
        excerpt_end=end,
    )


def _requested(
    label: str,
    *payloads: Mapping[str, object],
    kind: CandidateKind = CandidateKind.SKILL,
) -> RequestedTopic:
    """Build one requested topic with its public query payloads.

    Args:
        label: Public topic label the run must answer.
        payloads: Public query payloads; empty queries the label itself.
        kind: Canonical kind the request is missing.

    Returns:
        The requested topic.
    """
    return RequestedTopic(topic=label, kind=kind, queries=tuple(payloads))


def _empty_usage() -> TopicResearchUsage:
    """Return the usage a run that never reached the port reports.

    Returns:
        A usage of zero topics, queries, sources and excerpt bytes.
    """
    return TopicResearchUsage(topics=0, queries=0, sources=0, passage_bytes=0)


def _row_dump(
    engine: Engine,
) -> tuple[tuple[tuple[str, str, str, str, int], ...], tuple[tuple[str, str, str, int], ...]]:
    """Read every stored catalog row so a run can be proved not to have written one.

    Args:
        engine: Engine to read through.

    Returns:
        The entry rows and the alias rows, ordered, so two dumps compare equal exactly when the
        shared catalog is unchanged.
    """
    with engine.connect() as connection:
        entries = tuple(
            tuple(row)
            for row in connection.execute(
                sa.select(
                    CANONICAL_ENTRIES.c.canonical_id,
                    CANONICAL_ENTRIES.c.kind,
                    CANONICAL_ENTRIES.c.label,
                    CANONICAL_ENTRIES.c.status,
                    CANONICAL_ENTRIES.c.catalog_version,
                ).order_by(CANONICAL_ENTRIES.c.canonical_id)
            )
        )
        aliases = tuple(
            tuple(row)
            for row in connection.execute(
                sa.select(
                    CANONICAL_ALIASES.c.alias,
                    CANONICAL_ALIASES.c.canonical_id,
                    CANONICAL_ALIASES.c.status,
                    CANONICAL_ALIASES.c.catalog_version,
                ).order_by(CANONICAL_ALIASES.c.alias, CANONICAL_ALIASES.c.canonical_id)
            )
        )
    return entries, aliases


class _StatementRecorder:
    """Record every SQL statement one engine executes, so a test can prove a run only reads."""

    def __init__(self) -> None:
        """Start with no statements recorded."""
        self.statements: list[str] = []

    def __call__(
        self,
        connection: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: object,
    ) -> None:
        """Event callback: remember one statement's text and never its parameters.

        Args:
            connection: Connection the statement runs on; unused.
            cursor: DBAPI cursor; unused.
            statement: SQL text SQLAlchemy is about to execute.
            parameters: Bound parameters; deliberately never recorded, because a value could be
                private text.
            context: Execution context; unused.
            executemany: Whether the statement runs as a batch; unused.
        """
        self.statements.append(statement)


def _imported_modules(path: Path) -> set[str]:
    """Return every absolute module name one source file imports.

    Args:
        path: Python source file to parse.

    Returns:
        Dotted module names, including the names inside a `from` import. Relative imports are
        resolved against the file's package, so one cannot hide from the scan.
    """
    package_parts = list(path.relative_to(BACKEND_ROOT).with_suffix("").parts[:-1])
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                keep = len(package_parts) - (node.level - 1)
                base = ".".join([*package_parts[: max(keep, 0)], base]).rstrip(".")
            if not base:
                continue
            names.add(base)
            names.update(f"{base}.{alias.name}" for alias in node.names)
    return names


def test_known_skill_reuses_approved_knowledge_and_never_researches(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """A reviewed surface reuses its canonical entry and leaves the acquisition port untouched."""
    trace: list[str] = []
    acquisition = RecordingAcquisition(trace=trace)
    catalog = TracingCatalog(seeded, trace)
    report = research_topic([_requested(KNOWN_TOPIC)], catalog=catalog, acquisition=acquisition)

    assert trace == ["lookup"]
    assert acquisition.requests == []
    assert [outcome.outcome for outcome in report.outcomes] == [TopicOutcomeKind.REUSED]
    outcome = report.outcomes[0]
    assert outcome.reused_claim is not None
    assert outcome.reused_claim.canonical_id == KNOWN_CANONICAL_ID
    assert outcome.reused_claim.kind == "skill"
    assert outcome.reused_claim.status is KnowledgeStatus.ACCEPTED
    assert outcome.reused_claim.label == KNOWN_TOPIC
    assert outcome.passages == ()
    assert outcome.reason is None
    assert report.usage == _empty_usage()
    assert report.catalog_version == seeded.current_version()
    assert report.unresolved == ()


def test_ambiguous_reviewed_surface_defers_with_its_shortlist_and_no_research(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """A shared surface keeps both owners, its rationale and no acquisition at all."""
    acquisition = RecordingAcquisition()
    report = research_topic([_requested(AMBIGUOUS_TOPIC)], catalog=seeded, acquisition=acquisition)

    assert acquisition.requests == []
    outcome = report.outcomes[0]
    assert outcome.outcome is TopicOutcomeKind.DEFERRED
    assert outcome.reason is TopicUnresolvedReason.AMBIGUOUS_CANONICAL
    assert outcome.refusal is None
    assert outcome.passages == ()
    assert outcome.needs_review
    assert outcome.resolution is not None
    assert tuple(claim.canonical_id for claim in outcome.resolution.shortlist) == DI_OWNERS
    assert tuple(claim.sense is not None for claim in outcome.resolution.shortlist) == (True, True)
    assert outcome.resolution.outcome is ResolutionOutcome.AMBIGUOUS
    assert all(
        claim.canonical_id in outcome.resolution.rationale for claim in outcome.resolution.shortlist
    )
    extraction = extract_knowledge(report)
    assert extraction.proposals == ()
    assert extraction.unresolved == (outcome,)


def test_unknown_public_topic_is_researched_and_proposed_with_exact_spans(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """An unknown topic is looked up, then acquired once, and cites its own pinned passages."""
    corpus = FixtureTopicAcquisition()
    honest = corpus.research(TopicResearchRequest(queries=(PublicTopicQuery(topic=UNKNOWN_TOPIC),)))
    trace: list[str] = []
    acquisition = RecordingAcquisition(result=honest, trace=trace)
    report = research_topic(
        [_requested(UNKNOWN_TOPIC, {"topic": UNKNOWN_TOPIC, "domain": "backend"})],
        catalog=TracingCatalog(seeded, trace),
        acquisition=acquisition,
    )

    assert trace == ["lookup", "research"]
    assert len(acquisition.requests) == 1
    assert [query.topic for query in acquisition.requests[0].queries] == [UNKNOWN_TOPIC]
    outcome = report.outcomes[0]
    assert outcome.outcome is TopicOutcomeKind.PROPOSED
    assert outcome.reason is None
    assert outcome.domains == (TopicDomain.BACKEND,)
    assert outcome.resolution is not None
    assert outcome.resolution.outcome is ResolutionOutcome.NEW
    assert outcome.passages == tuple(sorted(outcome.passages, key=passage_order_key))
    assert ASYNC_OPEN_EXCERPT in {passage.excerpt for passage in outcome.passages}
    assert report.usage is not None
    assert report.usage.sources == len(outcome.passages)
    assert report.usage.topics == 1
    assert report.usage.queries == 1

    extraction = extract_knowledge(report)
    assert extraction.catalog_version == report.catalog_version
    assert extraction.usage == report.usage
    kinds = {proposal.kind for proposal in extraction.proposals}
    assert kinds == {ProposalKind.SKILL_CANDIDATE, ProposalKind.APPLICABILITY}
    for proposal in extraction.proposals:
        assert proposal.status is KnowledgeStatus.PROPOSED
        assert proposal.label == UNKNOWN_TOPIC
        assert proposal.domains == (TopicDomain.BACKEND,)
        pinned = proposal.span.passage
        assert proposal.span.excerpt == pinned.excerpt
        assert proposal.span.start == 0
        assert proposal.span.end == len(pinned.excerpt or "")
        assert proposal.span.byte_length == len((pinned.excerpt or "").encode("utf-8"))


def test_unknown_topic_outside_the_corpus_stays_unresolved_with_a_reason(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """A topic the frozen corpus does not cover is unresolved and invents nothing."""
    report = research_topic(
        [_requested(MISSING_TOPIC)],
        catalog=seeded,
        acquisition=FixtureTopicAcquisition(),
    )

    outcome = report.outcomes[0]
    assert outcome.outcome is TopicOutcomeKind.UNRESOLVED
    assert outcome.reason is TopicUnresolvedReason.NO_PERMITTED_SOURCE
    assert outcome.refusal is None
    assert outcome.passages == ()
    assert report.usage == TopicResearchUsage(topics=1, queries=1, sources=0, passage_bytes=0)
    extraction = extract_knowledge(report)
    assert extraction.proposals == ()
    assert extraction.unresolved == (outcome,)


def test_metadata_only_source_is_limited_with_partial_metadata_and_no_proposal(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """LK-03: a metadata-only record is reported without an excerpt instead of faking one."""
    report = research_topic(
        [_requested(METADATA_TOPIC)], catalog=seeded, acquisition=FixtureTopicAcquisition()
    )

    outcome = report.outcomes[0]
    assert outcome.outcome is TopicOutcomeKind.LIMITED
    assert outcome.reason is TopicUnresolvedReason.NO_PERMITTED_EXCERPT
    assert len(outcome.passages) == 1
    passage = outcome.passages[0]
    assert passage.excerpt is None
    assert passage.excerpt_bytes is None
    assert passage.reuse is PassageReuse.METADATA_ONLY
    assert passage.access is SourceAccessState.AVAILABLE
    assert passage.source_title == "Synthetic handbook: shader permutations"
    assert passage.version == "1.0"
    assert passage.locator == "chapter 9"
    assert passage.source_url.startswith("https://books.example.test/")
    extraction = extract_knowledge(report)
    assert extraction.proposals == ()
    assert extraction.unresolved == (outcome,)


def test_inaccessible_source_keeps_metadata_and_shows_no_excerpt(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """An unreadable source is reported as inaccessible and never quoted."""
    label = "Synthetic unreadable topic"
    corpus = FixtureTopicAcquisition(
        {
            label: (
                _record(
                    label=label,
                    title="Synthetic members-only note",
                    slug="members-only",
                    reuse=PassageReuse.CITATION_ONLY,
                    access=SourceAccessState.UNAVAILABLE,
                    text="A members-only note the corpus could not read.\n",
                ),
            )
        }
    )
    report = research_topic([_requested(label)], catalog=seeded, acquisition=corpus)

    outcome = report.outcomes[0]
    assert outcome.outcome is TopicOutcomeKind.LIMITED
    assert outcome.reason is TopicUnresolvedReason.NO_PERMITTED_EXCERPT
    assert len(outcome.passages) == 1
    assert outcome.passages[0].access is SourceAccessState.UNAVAILABLE
    assert outcome.passages[0].excerpt is None
    assert "could not read" not in repr(report)
    assert extract_knowledge(report).proposals == ()


def test_definition_is_proposed_only_when_the_passage_states_one(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """A definition proposal quotes the source's own sentence; a descriptive passage yields none."""
    corpus = FixtureTopicAcquisition(
        {
            DEFINED_TOPIC: (
                _record(
                    label=DEFINED_TOPIC,
                    title="Synthetic reference: cooperative cancellation",
                    slug="cooperative-cancellation",
                    text=DEFINED_TEXT,
                    excerpt=DEFINED_TEXT.strip(),
                ),
            ),
            UNDEFINED_TOPIC: (
                _record(
                    label=UNDEFINED_TOPIC,
                    title="Synthetic guide: frame pacing",
                    slug="frame-pacing",
                    text=UNDEFINED_TEXT,
                    excerpt=UNDEFINED_TEXT.strip(),
                ),
            ),
        }
    )
    report = research_topic(
        [_requested(DEFINED_TOPIC), _requested(UNDEFINED_TOPIC)],
        catalog=seeded,
        acquisition=corpus,
    )
    extraction = extract_knowledge(report)

    definitions = [
        proposal for proposal in extraction.proposals if proposal.kind is ProposalKind.DEFINITION
    ]
    assert [proposal.label for proposal in definitions] == [DEFINED_TOPIC]
    definition = definitions[0]
    assert definition.span.excerpt == DEFINITION_SENTENCE
    assert definition.span.start == 0
    assert definition.span.end == len(DEFINITION_SENTENCE)
    assert definition.span.passage.excerpt == DEFINED_TEXT.strip()
    assert definition.span.passage.version == "2026.01"
    assert definition.span.passage.locator == "section 1"
    assert all(
        proposal.label != UNDEFINED_TOPIC or proposal.kind is not ProposalKind.DEFINITION
        for proposal in extraction.proposals
    )
    undefined_proposals = [
        proposal for proposal in extraction.proposals if proposal.label == UNDEFINED_TOPIC
    ]
    assert {proposal.kind for proposal in undefined_proposals} == {
        ProposalKind.SKILL_CANDIDATE,
        ProposalKind.APPLICABILITY,
    }


def test_a_private_query_is_refused_before_the_port_and_never_echoed(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """LK-06: a payload carrying private text is refused whole and the text never travels."""
    private_note = "Synthetic candidate led the migration off the internal billing service"
    payloads = tuple(
        {
            "topic": UNKNOWN_TOPIC,
            field: private_note,
        }
        for field in PRIVATE_FIELDS
    )
    acquisition = RecordingAcquisition()
    for payload in payloads:
        report = research_topic(
            [_requested(UNKNOWN_TOPIC, payload)], catalog=seeded, acquisition=acquisition
        )

        outcome = report.outcomes[0]
        assert outcome.outcome is TopicOutcomeKind.UNRESOLVED
        assert outcome.reason is TopicUnresolvedReason.PRIVATE_QUERY
        assert outcome.refusal is TopicRefusal.PRIVATE_QUERY
        assert outcome.passages == ()
        assert private_note not in repr(report)
        assert private_note not in repr(extract_knowledge(report))
    assert acquisition.requests == []


def test_a_label_shaped_like_private_content_is_withheld_from_the_result(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """A private topic label is refused before the look-up and reported under a placeholder."""
    catalog = TracingCatalog(seeded)
    acquisition = RecordingAcquisition()
    report = research_topic(
        [
            _requested(PRIVATE_LABEL),
            _requested(f"{UNKNOWN_TOPIC}\nCandidate: synthetic person"),
        ],
        catalog=catalog,
        acquisition=acquisition,
    )

    assert catalog.lookups == 0
    assert acquisition.requests == []
    withheld = [outcome.topic for outcome in report.outcomes]
    assert all(topic.startswith(WITHHELD_TOPIC_LABEL) for topic in withheld)
    assert len(set(withheld)) == len(withheld)
    for outcome in report.outcomes:
        assert outcome.outcome is TopicOutcomeKind.UNRESOLVED
        assert outcome.reason is TopicUnresolvedReason.PRIVATE_QUERY
        assert outcome.refusal is TopicRefusal.PRIVATE_QUERY
        assert outcome.resolution is None
    assert "private employer" not in repr(report)
    assert "synthetic person" not in repr(report)


def test_only_public_query_fields_and_public_topic_data_cross_the_port(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """The one submitted batch carries the five approved fields and no private text at all."""
    payload = {
        "topic": UNKNOWN_TOPIC,
        "context_terms": ("cancellation",),
        "domain": "backend",
        "result_limit": 2,
    }
    acquisition = RecordingAcquisition(backend=FixtureTopicAcquisition())
    report = research_topic(
        [_requested(UNKNOWN_TOPIC, payload)], catalog=seeded, acquisition=acquisition
    )

    assert len(acquisition.requests) == 1
    request = acquisition.requests[0]
    assert len(request.queries) == 1
    query = request.queries[0]
    assert {field.name for field in dataclasses.fields(query)} == set(PUBLIC_QUERY_FIELDS)
    assert query.topic == UNKNOWN_TOPIC
    assert query.context_terms == ("cancellation",)
    assert query.domain is TopicDomain.BACKEND
    assert query.result_limit == 2
    assert "candidate" not in repr(request).casefold()
    assert report.outcomes[0].domains == (TopicDomain.BACKEND,)


def test_an_unusable_public_query_stays_unresolved_without_reaching_the_port(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """A public but unusable query set is refused whole, and nothing is acquired for it."""
    acquisition = RecordingAcquisition()
    over_limit = research_topic(
        [_requested(UNKNOWN_TOPIC, {"topic": UNKNOWN_TOPIC, "result_limit": 9})],
        catalog=seeded,
        acquisition=acquisition,
    )
    another_topic = research_topic(
        [_requested(UNKNOWN_TOPIC, {"topic": "Synthetic other topic"})],
        catalog=seeded,
        acquisition=acquisition,
    )
    disagreeing = research_topic(
        [
            _requested(
                UNKNOWN_TOPIC,
                {"topic": UNKNOWN_TOPIC, "result_limit": 1},
                {"topic": UNKNOWN_TOPIC, "result_limit": 2},
            )
        ],
        catalog=seeded,
        acquisition=acquisition,
    )

    for report in (over_limit, another_topic, disagreeing):
        outcome = report.outcomes[0]
        assert outcome.outcome is TopicOutcomeKind.UNRESOLVED
        assert outcome.reason is TopicUnresolvedReason.INVALID_QUERY
        assert outcome.refusal is TopicRefusal.INVALID_QUERY
        assert outcome.passages == ()
    assert acquisition.requests == []


def test_the_run_sends_at_most_three_topics_and_reports_the_fourth(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """The topic cap is enforced before the port and the residual unknown stays visible."""
    corpus = FixtureTopicAcquisition(
        {
            label: (
                _record(
                    label=label,
                    title=f"Synthetic reference: {label}",
                    slug=label.replace(" ", "-").casefold(),
                    text=f"A synthetic passage about {label.casefold()}.\n",
                    excerpt=f"A synthetic passage about {label.casefold()}.",
                ),
            )
            for label in BUDGET_TOPICS
        }
    )
    acquisition = RecordingAcquisition(backend=corpus)
    report = research_topic(
        [_requested(label) for label in BUDGET_TOPICS],
        catalog=seeded,
        acquisition=acquisition,
    )

    assert len(acquisition.requests) == 1
    submitted = {query.topic for query in acquisition.requests[0].queries}
    assert submitted == set(BUDGET_TOPICS[:MAX_TOPICS_PER_RUN])
    assert MAX_TOPICS_PER_RUN == 3
    by_topic = {outcome.topic: outcome for outcome in report.outcomes}
    for label in BUDGET_TOPICS[:MAX_TOPICS_PER_RUN]:
        assert by_topic[label].outcome is TopicOutcomeKind.PROPOSED
    refused = by_topic[BUDGET_TOPICS[MAX_TOPICS_PER_RUN]]
    assert refused.outcome is TopicOutcomeKind.UNRESOLVED
    assert refused.reason is TopicUnresolvedReason.BUDGET_EXHAUSTED
    assert refused.passages == ()
    assert report.usage is not None
    assert report.usage.topics == MAX_TOPICS_PER_RUN


def test_a_topic_with_more_queries_than_the_budget_is_refused_whole(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """One topic runs at most three queries; a fourth refuses the topic instead of narrowing it."""
    payloads = tuple({"topic": UNKNOWN_TOPIC} for _ in range(MAX_QUERIES_PER_TOPIC + 1))
    acquisition = RecordingAcquisition()
    report = research_topic(
        [_requested(UNKNOWN_TOPIC, *payloads)], catalog=seeded, acquisition=acquisition
    )

    outcome = report.outcomes[0]
    assert outcome.outcome is TopicOutcomeKind.UNRESOLVED
    assert outcome.reason is TopicUnresolvedReason.BUDGET_EXHAUSTED
    assert outcome.refusal is TopicRefusal.BUDGET_EXHAUSTED
    assert acquisition.requests == []


def test_a_topic_with_more_sources_than_the_limit_is_budget_exhausted(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """The source cap stops the run instead of returning a silently narrowed result."""
    label = "Synthetic crowded topic"
    corpus = FixtureTopicAcquisition(
        {
            label: tuple(
                _record(
                    label=label,
                    title=f"Synthetic reference {index}",
                    slug=f"crowded-{index}",
                    text="A synthetic passage with a sentence.\n",
                    excerpt="A synthetic passage with a sentence.",
                )
                for index in range(6)
            )
        }
    )
    report = research_topic([_requested(label)], catalog=seeded, acquisition=corpus)

    outcome = report.outcomes[0]
    assert outcome.outcome is TopicOutcomeKind.UNRESOLVED
    assert outcome.reason is TopicUnresolvedReason.BUDGET_EXHAUSTED
    assert outcome.refusal is TopicRefusal.BUDGET_EXHAUSTED
    assert outcome.passages == ()
    assert report.usage is None


def test_an_excerpt_over_the_byte_ceiling_is_refused_not_shortened(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """The passage byte ceiling refuses the excerpt whole, and nothing of it is reported."""
    label = "Synthetic oversized topic"
    oversized = "x" * (MAX_PASSAGE_BYTES + 1)
    corpus = FixtureTopicAcquisition(
        {
            label: (
                _record(
                    label=label,
                    title="Synthetic oversized reference",
                    slug="oversized",
                    text=f"{oversized}\n",
                    excerpt=oversized,
                ),
            )
        }
    )
    report = research_topic([_requested(label)], catalog=seeded, acquisition=corpus)

    outcome = report.outcomes[0]
    assert outcome.outcome is TopicOutcomeKind.UNRESOLVED
    assert outcome.reason is TopicUnresolvedReason.BUDGET_EXHAUSTED
    assert outcome.passages == ()
    assert "xxxx" not in repr(report)
    assert report.usage is None


def test_an_adapter_failure_stays_unresolved_and_preserves_the_catalog(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """A failing adapter leaves the topic unresolved, the catalog unchanged and usage unknown."""
    before = _row_dump(_cast_engine(seeded))
    outage = RecordingAcquisition(
        error=ProviderFailure(ErrorCode.PROVIDER_UNAVAILABLE, "The source provider is unavailable.")
    )
    report = research_topic([_requested(UNKNOWN_TOPIC)], catalog=seeded, acquisition=outage)

    outcome = report.outcomes[0]
    assert outcome.outcome is TopicOutcomeKind.UNRESOLVED
    assert outcome.reason is TopicUnresolvedReason.ADAPTER_FAILURE
    assert outcome.refusal is None
    assert outcome.passages == ()
    assert report.usage is None
    assert _row_dump(_cast_engine(seeded)) == before


def test_a_refused_batch_maps_its_typed_kind_onto_the_outcomes(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """A whole-batch refusal becomes an unresolved topic with the port's own refusal kind."""
    refusal = TopicResearchError(TopicRefusal.MALFORMED_RECORD, "a safe engine sentence")
    report = research_topic(
        [_requested(UNKNOWN_TOPIC)],
        catalog=seeded,
        acquisition=RecordingAcquisition(error=refusal),
    )

    outcome = report.outcomes[0]
    assert outcome.outcome is TopicOutcomeKind.UNRESOLVED
    assert outcome.reason is TopicUnresolvedReason.MALFORMED_RECORD
    assert outcome.refusal is TopicRefusal.MALFORMED_RECORD
    assert report.usage is None


def test_a_result_for_another_topic_set_is_an_adapter_failure(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """An adapter that answers another topic cannot have its passages attributed to this one."""
    other = TopicResult(
        topic="Synthetic other topic",
        status=TopicStatus.NOT_FOUND,
        reason="no permitted synthetic source covers this public topic",
    )
    result = TopicResearchResult(
        results=(other,), usage=TopicResearchUsage(topics=1, queries=1, sources=0, passage_bytes=0)
    )
    report = research_topic(
        [_requested(UNKNOWN_TOPIC)],
        catalog=seeded,
        acquisition=RecordingAcquisition(result=result),
    )

    outcome = report.outcomes[0]
    assert outcome.outcome is TopicOutcomeKind.UNRESOLVED
    assert outcome.reason is TopicUnresolvedReason.ADAPTER_FAILURE
    assert outcome.passages == ()
    assert report.usage is None


def test_a_result_that_miscounts_its_queries_is_an_adapter_failure(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """Usage is never trusted below the request: a query count that disagrees is not reported."""
    corpus = FixtureTopicAcquisition()
    honest = corpus.research(TopicResearchRequest(queries=(PublicTopicQuery(topic=UNKNOWN_TOPIC),)))
    undercounted = TopicResearchResult(
        results=honest.results,
        usage=TopicResearchUsage(
            topics=honest.usage.topics,
            queries=honest.usage.queries + 1,
            sources=honest.usage.sources,
            passage_bytes=honest.usage.passage_bytes,
        ),
    )
    report = research_topic(
        [_requested(UNKNOWN_TOPIC)],
        catalog=seeded,
        acquisition=RecordingAcquisition(result=undercounted),
    )

    outcome = report.outcomes[0]
    assert outcome.outcome is TopicOutcomeKind.UNRESOLVED
    assert outcome.reason is TopicUnresolvedReason.ADAPTER_FAILURE
    assert report.usage is None


def test_equal_inputs_produce_equal_results_and_no_shared_growth(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """Two identical runs agree, and neither writes a catalog row nor issues a write statement."""
    before = _row_dump(_cast_engine(seeded))
    recorder = _StatementRecorder()
    engine = _cast_engine(seeded)
    sa_event.listen(engine, "before_cursor_execute", recorder)
    try:
        first = research_topic(
            [_requested(UNKNOWN_TOPIC), _requested(KNOWN_TOPIC), _requested(AMBIGUOUS_TOPIC)],
            catalog=seeded,
            acquisition=FixtureTopicAcquisition(),
        )
        second = research_topic(
            [_requested(UNKNOWN_TOPIC), _requested(KNOWN_TOPIC), _requested(AMBIGUOUS_TOPIC)],
            catalog=seeded,
            acquisition=FixtureTopicAcquisition(),
        )
    finally:
        sa_event.remove(engine, "before_cursor_execute", recorder)

    assert first == second
    assert extract_knowledge(first) == extract_knowledge(second)
    assert recorder.statements
    assert all(statement.lstrip().upper().startswith("SELECT") for statement in recorder.statements)
    assert _row_dump(engine) == before
    assert seeded.current_version() == first.catalog_version


def test_reordered_requests_produce_the_same_report(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """Topic order is the report's own, so input order cannot change a result."""
    forward = research_topic(
        [_requested(UNKNOWN_TOPIC), _requested(KNOWN_TOPIC)],
        catalog=seeded,
        acquisition=FixtureTopicAcquisition(),
    )
    reversed_order = research_topic(
        [_requested(KNOWN_TOPIC), _requested(UNKNOWN_TOPIC)],
        catalog=seeded,
        acquisition=FixtureTopicAcquisition(),
    )

    assert [outcome.topic for outcome in forward.outcomes] == sorted(
        [outcome.topic for outcome in reversed_order.outcomes],
        key=str.casefold,
    )
    assert {outcome.topic: outcome.outcome for outcome in forward.outcomes} == {
        outcome.topic: outcome.outcome for outcome in reversed_order.outcomes
    }


def test_an_empty_or_duplicated_request_is_refused_before_any_lookup(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """A request that cannot be answered once is refused whole, naming no label."""
    catalog = TracingCatalog(seeded)
    acquisition = RecordingAcquisition()
    with pytest.raises(ValidationFailure) as empty:
        research_topic([], catalog=catalog, acquisition=acquisition)
    with pytest.raises(ValidationFailure) as duplicated:
        research_topic(
            [_requested(KNOWN_TOPIC), _requested(KNOWN_TOPIC.casefold())],
            catalog=catalog,
            acquisition=acquisition,
        )

    for failure in (empty, duplicated):
        assert failure.value.code is ErrorCode.INVALID_DOCUMENT
        assert failure.value.details.get("field") == "topics"
        assert KNOWN_TOPIC not in failure.value.message
    assert catalog.lookups == 0
    assert acquisition.requests == []


def test_a_label_the_resolver_cannot_treat_as_one_mention_stays_unresolved(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """A publishable label beyond the resolver's token bound is unresolved, not truncated."""
    long_label = " ".join("a" for _ in range(13))
    acquisition = RecordingAcquisition()
    report = research_topic([_requested(long_label)], catalog=seeded, acquisition=acquisition)

    outcome = report.outcomes[0]
    assert outcome.outcome is TopicOutcomeKind.UNRESOLVED
    assert outcome.reason is TopicUnresolvedReason.INVALID_QUERY
    assert outcome.resolution is None
    assert acquisition.requests == []


def test_outcome_types_refuse_values_that_would_hide_an_answer(
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """A reuse cannot carry a passage, and a proposal cannot claim a definition it never quotes."""
    corpus = FixtureTopicAcquisition()
    passage = (
        corpus.research(TopicResearchRequest(queries=(PublicTopicQuery(topic=UNKNOWN_TOPIC),)))
        .results[0]
        .passages[0]
    )
    reuse = research_topic(
        [_requested(KNOWN_TOPIC)], catalog=seeded, acquisition=RecordingAcquisition()
    ).outcomes[0]

    with pytest.raises(ValueError):
        TopicOutcome(
            topic=KNOWN_TOPIC,
            outcome=TopicOutcomeKind.REUSED,
            kind=CandidateKind.SKILL,
            resolution=reuse.resolution,
            passages=(passage,),
        )
    with pytest.raises(ValueError):
        PassageSpan(passage=passage, start=0, end=1, excerpt="not the passage's own text")
    with pytest.raises(ValueError):
        PassageSpan(passage=passage, start=5, end=2, excerpt="")
    with pytest.raises(ValueError):
        KnowledgeProposal(
            kind=ProposalKind.DEFINITION,
            label=UNKNOWN_TOPIC,
            span=PassageSpan(
                passage=passage,
                start=0,
                end=len(passage.excerpt or ""),
                excerpt=passage.excerpt or "",
            ),
        )
    with pytest.raises(ValueError):
        TopicResearchReport(
            catalog_version=None,
            outcomes=(reuse, reuse),
            usage=_empty_usage(),
        )
    with pytest.raises(ValueError):
        KnowledgeExtraction(
            catalog_version=None,
            topics=(),
            usage=_empty_usage(),
        )


def test_the_operation_names_are_the_engine_catalogue_names() -> None:
    """The two callables carry the operation names I1.25 registers, spelled once here."""
    assert (RESEARCH_TOPIC, EXTRACT_KNOWLEDGE) == ("research_topic", "extract_knowledge")


def test_the_module_imports_no_transport_provider_or_api(
    monkeypatch: pytest.MonkeyPatch,
    seeded: SqliteKnowledgeCatalog,
) -> None:
    """The runtime imports no socket, client or provider and works with sockets refused."""
    imported = _imported_modules(MODULE_PATH)
    offenders = sorted(
        name
        for name in imported
        if any(
            name == prefix or name.startswith(f"{prefix}.") for prefix in FORBIDDEN_IMPORT_PREFIXES
        )
    )

    def _refuse_socket(*args: object, **kwargs: object) -> None:
        raise AssertionError("a research run must not open a socket")

    monkeypatch.setattr(socket, "socket", _refuse_socket)
    report = research_topic(
        [_requested(UNKNOWN_TOPIC)], catalog=seeded, acquisition=FixtureTopicAcquisition()
    )

    assert offenders == []
    assert report.outcomes[0].outcome is TopicOutcomeKind.PROPOSED


def _cast_engine(catalog: SqliteKnowledgeCatalog) -> Engine:
    """Reach the engine a seeded catalog wraps, so a test can read the same database.

    The adapter keeps its engine private on purpose; a test that proves a read-only run needs the
    same connection and uses the documented attribute rather than opening a second engine.

    Args:
        catalog: Seeded catalog adapter.

    Returns:
        The engine the adapter was built with.
    """
    engine = getattr(catalog, "_engine", None)
    if not isinstance(engine, Engine):
        raise AssertionError("the seeded catalog does not expose its engine")
    return engine
