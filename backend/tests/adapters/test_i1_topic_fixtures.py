"""Adapter tests for the frozen public passage boundary: public queries, pinned passages, budgets.

Plan I1.18 (LKRES sections 4, 5 and 9; Engine Spec section 4.2 `research_topic` and section 4.4
budgets; acceptance case LK-03) requires public-safe queries only, results that pin the passage
version, locator, allowed reuse and byte count, no excerpt for an inaccessible or metadata-only
record, an explicit reason when a topic is uncovered, deterministic ordering and hard budgets. Every
case here runs offline against the synthetic corpus the adapter ships: the hosts are under the
reserved `.test` TLD, every sentence is invented for this repository, and the suite's autouse
network guard stays enabled. One test additionally makes socket construction impossible and scans
both modules' imports, so "local data only" is proved rather than assumed.
"""

from __future__ import annotations

import ast
import dataclasses
import socket
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Final, cast

import pytest

from roleward.adapters.topic_fixtures import (
    ASYNC_OPEN_EXCERPT,
    ASYNC_OPEN_TEXT,
    CUDA_EXCERPT,
    DOMAIN_MISMATCH_REASON,
    FIXTURE_RETRIEVED_AT,
    FIXTURE_TOPIC_ASYNC,
    FIXTURE_TOPIC_CUDA,
    FIXTURE_TOPIC_SHADERS,
    FIXTURE_TOPIC_TIMING,
    FIXTURE_TOPICS,
    INACCESSIBLE_DECLARED_TEXT,
    NO_EXCERPT_REASON,
    NO_SOURCE_REASON,
    SHADER_DECLARED_TEXT,
    FixtureSource,
    FixtureTopicAcquisition,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.sources import SourceAccessState
from roleward.engine.ports.topic_research import (
    MAX_CONTEXT_TERMS,
    MAX_PASSAGE_BYTES,
    MAX_QUERIES_PER_TOPIC,
    MAX_SOURCES_PER_TOPIC,
    MAX_TOPICS_PER_RUN,
    PUBLIC_QUERY_FIELDS,
    TOPIC_POLICY_VERSION,
    PassageReuse,
    PublicTopicQuery,
    TopicAcquisition,
    TopicDomain,
    TopicPassage,
    TopicRefusal,
    TopicResearchError,
    TopicResearchRequest,
    TopicResearchResult,
    TopicResearchUsage,
    TopicResult,
    TopicStatus,
    build_public_query,
    build_topic_request,
    normalise_topic_label,
    passage_order_key,
)

#: Backend root resolved from this file, so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: Port module the import scan reads.
PORT_MODULE_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "engine" / "ports" / "topic_research.py"

#: Adapter module the import scan reads.
ADAPTER_MODULE_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "adapters" / "topic_fixtures.py"

#: Modules neither the port nor the adapter may import.
#:
#: A socket, TLS client, HTTP client or event loop would let the frozen corpus reach the network; a
#: provider SDK would couple acquisition to a model; the source-URL port is a different failure
#: domain with a different rights story, so a topic passage must not acquire a job-advert fetch.
FORBIDDEN_IMPORT_PREFIXES: Final[tuple[str, ...]] = (
    "socket",
    "ssl",
    "http",
    "urllib.request",
    "urllib.error",
    "httpx",
    "requests",
    "aiohttp",
    "asyncio",
    "openai",
    "anthropic",
    "roleward.adapters.llm",
    "roleward.api",
    "roleward.engine.ports.model_source_acquisition",
    "roleward.engine.ports.source_acquisition",
    "roleward.engine.ports.model_gateway",
    "roleward.engine.runtime.facade",
)

#: Public topic label of the synthetic corpus these tests build.
SYNTHETIC_TOPIC: Final[str] = "Synthetic overlap topic"

#: Passage the synthetic reference record cites.
SYNTHETIC_EXCERPT: Final[str] = "A scope owns the tasks it starts and cancels them together."

#: Text of the synthetic reference record, one sentence and a trailing newline.
SYNTHETIC_TEXT: Final[str] = f"{SYNTHETIC_EXCERPT}\n"

#: Field names no public query may ever carry (LK-06; LKRES section 4 step 3).
PRIVATE_FIELDS: Final[tuple[str, ...]] = (
    "candidate_name",
    "cv_text",
    "employer",
    "learner_note",
    "answer",
    "owner_id",
    "journey_id",
    "scope",
)

#: The valid reference record of these tests, copied and altered per case.
BASE_SOURCE: Final[FixtureSource] = FixtureSource(
    title="Synthetic reference: overlapping scopes",
    publisher="Example Docs",
    url="https://docs.example.test/backend/scopes",
    domain=TopicDomain.BACKEND,
    topics=(SYNTHETIC_TOPIC,),
    summary="Overlapping scopes, shared state and cancellation boundaries.",
    retrieved_at=FIXTURE_RETRIEVED_AT,
    version="2026.02",
    locator="section 1.1",
    reuse=PassageReuse.OPEN_LICENCE,
    access=SourceAccessState.AVAILABLE,
    text=SYNTHETIC_TEXT,
    excerpt_start=0,
    excerpt_end=len(SYNTHETIC_EXCERPT),
)


@dataclass(frozen=True, slots=True)
class MalformedCase:
    """One corpus defect and the field the adapter must name when it refuses it.

    Attributes:
        label: Short identifier used as the pytest parameter id.
        field: Record field the `MALFORMED_RECORD` refusal must report.
        build: Callable that builds the defective corpus, so each case owns its own shape.
    """

    label: str
    field: str
    build: Callable[[], Mapping[str, tuple[FixtureSource, ...]]]


def _source(**changes: object) -> FixtureSource:
    """Return the valid reference record with the given fields replaced.

    Args:
        **changes: Field values to override, including deliberately invalid ones.

    Returns:
        A record equal to `BASE_SOURCE` except for the named fields.
    """
    return replace(BASE_SOURCE, **changes)


def _corpus(label: str, *records: FixtureSource) -> Mapping[str, tuple[FixtureSource, ...]]:
    """Build a one-topic corpus.

    Args:
        label: Public topic label the records answer.
        *records: Records filed under that label.

    Returns:
        The corpus mapping the adapter validates at construction.
    """
    return {label: tuple(records)}


def _query(
    topic: str = FIXTURE_TOPIC_ASYNC,
    *,
    context_terms: tuple[str, ...] = (),
    domain: TopicDomain | None = None,
    result_limit: int = MAX_SOURCES_PER_TOPIC,
) -> PublicTopicQuery:
    """Build one public query for a test.

    Args:
        topic: Public topic label.
        context_terms: Optional public context terms.
        domain: Optional domain hint.
        result_limit: Most sources the topic may pin.

    Returns:
        The validated public query.
    """
    return PublicTopicQuery(
        topic=topic,
        context_terms=context_terms,
        domain=domain,
        result_limit=result_limit,
    )


def _request(*queries: PublicTopicQuery) -> TopicResearchRequest:
    """Build one validated public batch.

    Args:
        *queries: Public queries of the run.

    Returns:
        The validated request.
    """
    return TopicResearchRequest(queries=queries)


def _refusal(build: Callable[[], object]) -> TopicResearchError:
    """Run one callable, requiring its typed refusal rather than a value.

    Args:
        build: Callable that should raise `TopicResearchError`.

    Returns:
        The refusal it raised.
    """
    with pytest.raises(TopicResearchError) as caught:
        build()
    return caught.value


def _corpus_case(
    corpus: Mapping[str, tuple[FixtureSource, ...]] | None = None,
) -> FixtureTopicAcquisition:
    """Build one fixture adapter over a corpus, defaulting to the shipped one.

    Args:
        corpus: Corpus to validate; `None` uses `FIXTURE_TOPICS`.

    Returns:
        The adapter.
    """
    return FixtureTopicAcquisition(corpus)


def _passage(result: TopicResearchResult, url: str) -> TopicPassage:
    """Return the pinned passage of one source URL.

    Args:
        result: Research result under test.
        url: Canonical source URL to find.

    Returns:
        The pinned passage for that source.

    Raises:
        AssertionError: If the result pins no passage for the URL.
    """
    for topic_result in result.results:
        for passage in topic_result.passages:
            if passage.source_url == url:
                return passage
    raise AssertionError(f"no passage was pinned for {url}")


def _imported_modules(path: Path) -> set[str]:
    """Return every absolute module name one source file imports.

    Args:
        path: Python source file to parse.

    Returns:
        Dotted module names, including the names inside a `from` import. Relative imports are
        resolved against the file's package, so a relative import cannot hide from the scan.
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


MALFORMED_CASES: Final[tuple[MalformedCase, ...]] = (
    MalformedCase("blank-title", "title", lambda: _corpus(SYNTHETIC_TOPIC, _source(title=" "))),
    MalformedCase(
        "blank-locator", "locator", lambda: _corpus(SYNTHETIC_TOPIC, _source(locator=""))
    ),
    MalformedCase(
        "blank-version", "version", lambda: _corpus(SYNTHETIC_TOPIC, _source(version=""))
    ),
    MalformedCase(
        "blank-summary", "summary", lambda: _corpus(SYNTHETIC_TOPIC, _source(summary="  "))
    ),
    MalformedCase(
        "blank-publisher",
        "publisher",
        lambda: _corpus(SYNTHETIC_TOPIC, _source(publisher="")),
    ),
    MalformedCase(
        "plain-http-url",
        "url",
        lambda: _corpus(SYNTHETIC_TOPIC, _source(url="http://docs.example.test/backend/scopes")),
    ),
    MalformedCase(
        "real-host-url",
        "url",
        lambda: _corpus(SYNTHETIC_TOPIC, _source(url="https://docs.example.com/backend/scopes")),
    ),
    MalformedCase(
        "naive-date",
        "retrieved_at",
        lambda: _corpus(SYNTHETIC_TOPIC, _source(retrieved_at=datetime(2026, 2, 3, 9, 30))),
    ),
    MalformedCase(
        "unknown-reuse",
        "reuse",
        lambda: _corpus(SYNTHETIC_TOPIC, _source(reuse="citation_only")),
    ),
    MalformedCase(
        "unknown-access",
        "access",
        lambda: _corpus(SYNTHETIC_TOPIC, _source(access="available")),
    ),
    MalformedCase(
        "undotted-domain",
        "domain",
        lambda: _corpus(SYNTHETIC_TOPIC, _source(domain="backend")),
    ),
    MalformedCase(
        "permitted-without-text",
        "text",
        lambda: _corpus(SYNTHETIC_TOPIC, _source(text=None, excerpt_start=None, excerpt_end=None)),
    ),
    MalformedCase(
        "span-past-text",
        "excerpt",
        lambda: _corpus(
            SYNTHETIC_TOPIC,
            _source(excerpt_start=0, excerpt_end=len(SYNTHETIC_TEXT) + 5),
        ),
    ),
    MalformedCase(
        "reversed-span",
        "excerpt",
        lambda: _corpus(SYNTHETIC_TOPIC, _source(excerpt_start=6, excerpt_end=3)),
    ),
    MalformedCase(
        "blank-span",
        "excerpt",
        lambda: _corpus(
            SYNTHETIC_TOPIC,
            _source(text="   \n", excerpt_start=0, excerpt_end=3),
        ),
    ),
    MalformedCase(
        "unencoded-text",
        "text",
        lambda: _corpus(
            SYNTHETIC_TOPIC,
            _source(text="\ud800 lone surrogate\n", excerpt_start=0, excerpt_end=2),
        ),
    ),
    MalformedCase(
        "empty-topic-entry",
        "sources",
        lambda: {SYNTHETIC_TOPIC: ()},
    ),
    MalformedCase(
        "undeclared-topic",
        "topics",
        lambda: _corpus(SYNTHETIC_TOPIC, _source(topics=("Another public topic",))),
    ),
    MalformedCase(
        "unnormalised-topic",
        "topics",
        lambda: _corpus(SYNTHETIC_TOPIC, _source(topics=(f"  {SYNTHETIC_TOPIC} ",))),
    ),
    MalformedCase(
        "duplicate-url",
        "sources",
        lambda: _corpus(SYNTHETIC_TOPIC, _source(), _source(title="Synthetic duplicate copy")),
    ),
    MalformedCase(
        "duplicate-topic-after-fold",
        "topic",
        lambda: {
            SYNTHETIC_TOPIC: (_source(),),
            SYNTHETIC_TOPIC.upper(): (_source(),),
        },
    ),
)


def test_public_query_type_carries_only_the_approved_fields() -> None:
    """The request type holds exactly the five public fields and no private one (LK-06)."""
    declared = {field.name for field in dataclasses.fields(PublicTopicQuery)}

    assert declared == PUBLIC_QUERY_FIELDS
    assert PUBLIC_QUERY_FIELDS == {
        "topic",
        "context_terms",
        "domain",
        "result_limit",
        "policy_version",
    }
    assert declared.isdisjoint(PRIVATE_FIELDS)


@pytest.mark.parametrize("field", PRIVATE_FIELDS)
def test_private_field_in_a_query_is_refused_before_acquisition(field: str) -> None:
    """A mapping naming any private field is refused whole, and the value never travels (LK-06)."""
    payload: dict[str, object] = {"topic": FIXTURE_TOPIC_ASYNC, field: "Synthetic private value"}

    error = _refusal(lambda: build_public_query(payload))

    assert error.kind is TopicRefusal.PRIVATE_QUERY
    assert error.code is ErrorCode.POLICY_REJECTED
    assert error.details == {"field": "query"}
    assert error.retryable is False
    assert "Synthetic private value" not in str(error)
    assert field not in str(error)


def test_label_shaped_private_content_is_refused_by_the_type_itself() -> None:
    """A label carrying a line break or running past its bound is refused as private content."""
    long_label = "a" * (MAX_TOPICS_PER_RUN * 60)
    cases: tuple[Callable[[], object], ...] = (
        lambda: PublicTopicQuery(topic=f"{FIXTURE_TOPIC_ASYNC}\nCandidate: synthetic person"),
        lambda: PublicTopicQuery(topic=long_label),
        lambda: PublicTopicQuery(topic=FIXTURE_TOPIC_ASYNC, context_terms=("embedded\nterm",)),
        lambda: build_public_query({"topic": "Python async tasks\rshared note"}),
    )

    for build in cases:
        error = _refusal(build)

        assert error.kind is TopicRefusal.PRIVATE_QUERY
        assert error.code is ErrorCode.POLICY_REJECTED


def test_unusable_public_query_names_the_field_that_failed() -> None:
    """A public query that is shaped wrongly is an INVALID_QUERY naming its own field."""
    cases: tuple[tuple[Callable[[], object], str], ...] = (
        (lambda: _query("  Python async tasks"), "topic"),
        (lambda: _query(""), "topic"),
        (lambda: _query(FIXTURE_TOPIC_ASYNC, context_terms=("a", "b", "c", "d")), "context_terms"),
        (lambda: _query(FIXTURE_TOPIC_ASYNC, result_limit=0), "result_limit"),
        (
            lambda: _query(FIXTURE_TOPIC_ASYNC, result_limit=MAX_SOURCES_PER_TOPIC + 1),
            "result_limit",
        ),
        (
            lambda: build_public_query({"topic": FIXTURE_TOPIC_ASYNC, "policy_version": "v2"}),
            "policy_version",
        ),
        (
            lambda: build_public_query({"topic": FIXTURE_TOPIC_ASYNC, "domain": "frontend"}),
            "domain",
        ),
        (
            lambda: build_public_query({"topic": FIXTURE_TOPIC_ASYNC, "context_terms": "split"}),
            "context_terms",
        ),
    )

    for build, field in cases:
        error = _refusal(build)

        assert error.kind is TopicRefusal.INVALID_QUERY
        assert error.code is ErrorCode.INVALID_DOCUMENT
        assert error.details["field"] == field
        assert error.retryable is False


def test_label_normalisation_collapses_spacing_once() -> None:
    """Normalising trims and single-spaces a label without touching its words or case."""
    assert normalise_topic_label("  Python   async\ttasks ") == "Python async tasks"
    assert normalise_topic_label("CUDA memory coalescing") == "CUDA memory coalescing"


def test_batch_refuses_more_topics_than_the_run_budget() -> None:
    """A fourth topic is a budget refusal, not a silently narrowed run (Engine Spec section 4.4)."""
    queries = (
        _query(FIXTURE_TOPIC_ASYNC),
        _query(FIXTURE_TOPIC_CUDA),
        _query(FIXTURE_TOPIC_TIMING),
        _query(FIXTURE_TOPIC_SHADERS),
    )

    error = _refusal(lambda: _request(*queries))

    assert error.kind is TopicRefusal.BUDGET_EXHAUSTED
    assert error.code is ErrorCode.BUDGET_EXCEEDED
    assert error.details == {"field": "topics", "limit": MAX_TOPICS_PER_RUN}
    assert error.retryable is False


def test_batch_refuses_more_queries_per_topic_than_the_budget() -> None:
    """A fourth query for one topic is a budget refusal, not a dropped query."""
    queries = tuple(
        _query(FIXTURE_TOPIC_ASYNC, context_terms=(f"term{index}",))
        for index in range(MAX_QUERIES_PER_TOPIC + 1)
    )

    error = _refusal(lambda: _request(*queries))

    assert error.kind is TopicRefusal.BUDGET_EXHAUSTED
    assert error.details == {"field": "queries", "limit": MAX_QUERIES_PER_TOPIC}


def test_topic_queries_must_share_one_result_limit() -> None:
    """Two queries of one topic may not disagree about the topic's result budget."""
    error = _refusal(
        lambda: _request(
            _query(FIXTURE_TOPIC_ASYNC, result_limit=1),
            _query(FIXTURE_TOPIC_ASYNC, context_terms=("cancellation",), result_limit=2),
        )
    )

    assert error.kind is TopicRefusal.INVALID_QUERY
    assert error.details == {"field": "result_limit"}


def test_batch_refuses_a_duck_typed_entry_as_a_private_query() -> None:
    """A batch entry that is not a `PublicTopicQuery` could carry any field, so it is refused."""
    smuggled = cast(PublicTopicQuery, {"topic": FIXTURE_TOPIC_ASYNC, "candidate_name": "Synthetic"})

    error = _refusal(lambda: TopicResearchRequest(queries=(smuggled,)))

    assert error.kind is TopicRefusal.PRIVATE_QUERY
    assert error.details == {"field": "queries"}


def test_topic_with_more_sources_than_its_limit_is_budget_exhausted() -> None:
    """A topic matching more sources than its limit stops the run instead of shortening it."""
    corpus = _corpus(
        SYNTHETIC_TOPIC,
        _source(),
        _source(title="Synthetic second reference", url="https://docs.example.test/backend/more"),
    )
    adapter = _corpus_case(corpus)

    error = _refusal(lambda: adapter.research(_request(_query(SYNTHETIC_TOPIC, result_limit=1))))

    assert error.kind is TopicRefusal.BUDGET_EXHAUSTED
    assert error.code is ErrorCode.BUDGET_EXCEEDED
    assert error.details == {"field": "sources", "limit": 1}
    assert "A scope owns the tasks" not in str(error)


def test_excerpt_over_the_byte_ceiling_is_refused_not_truncated() -> None:
    """An over-ceiling excerpt stops the run; the quote is never shortened to fit (section 4.4)."""
    oversized = "x" * (MAX_PASSAGE_BYTES + 1)
    corpus = _corpus(
        SYNTHETIC_TOPIC,
        _source(
            title="Synthetic long passage",
            text=oversized,
            excerpt_start=0,
            excerpt_end=len(oversized),
        ),
    )
    adapter = _corpus_case(corpus)

    error = _refusal(lambda: adapter.research(_request(_query(SYNTHETIC_TOPIC))))

    assert error.kind is TopicRefusal.BUDGET_EXHAUSTED
    assert error.code is ErrorCode.BUDGET_EXCEEDED
    assert error.details == {"field": "excerpt", "limit": MAX_PASSAGE_BYTES}
    assert "xxxxx" not in str(error)


def test_permitted_passage_pins_version_locator_reuse_and_counts() -> None:
    """A permitted passage pins its source, locator, version, date, reuse and exact excerpt size."""
    result = _corpus_case().research(_request(_query(FIXTURE_TOPIC_ASYNC)))

    passage = _passage(result, "https://docs.example.test/backend/asyncio/task-groups")

    assert isinstance(_corpus_case(), TopicAcquisition)
    assert passage.source_title == "Synthetic reference: asyncio task groups"
    assert passage.publisher == "Example Docs"
    assert passage.source_url == "https://docs.example.test/backend/asyncio/task-groups"
    assert passage.locator == "section 4.2, page 3"
    assert passage.version == "2026.01"
    assert passage.retrieved_at == FIXTURE_RETRIEVED_AT
    assert passage.retrieved_at.utcoffset() is not None
    assert passage.reuse is PassageReuse.OPEN_LICENCE
    assert passage.access is SourceAccessState.AVAILABLE
    assert passage.excerpt is not None
    assert passage.excerpt == ASYNC_OPEN_EXCERPT
    assert passage.excerpt in ASYNC_OPEN_TEXT
    assert passage.excerpt_code_points == len(ASYNC_OPEN_EXCERPT)
    assert passage.excerpt_bytes == len(ASYNC_OPEN_EXCERPT.encode("utf-8"))
    assert passage.matched_terms == ("async", "python", "tasks")


def test_byte_count_measures_utf8_bytes_not_code_points() -> None:
    """A passage with multi-byte characters reports more bytes than code points."""
    result = _corpus_case().research(_request(_query(FIXTURE_TOPIC_CUDA)))

    passage = _passage(result, "https://docs.example.test/cuda/memory/coalescing")

    assert passage.excerpt == CUDA_EXCERPT
    assert passage.excerpt_code_points == len(CUDA_EXCERPT)
    assert passage.excerpt_bytes == len(CUDA_EXCERPT.encode("utf-8"))
    assert passage.excerpt_bytes is not None
    assert passage.excerpt_code_points is not None
    assert passage.excerpt_bytes > passage.excerpt_code_points


def test_metadata_only_record_is_incomplete_and_has_no_excerpt() -> None:
    """A metadata-only record pins metadata, no excerpt and a visible reason (LK-03)."""
    result = _corpus_case().research(_request(_query(FIXTURE_TOPIC_SHADERS)))

    assert len(result.results) == 1
    topic_result = result.results[0]
    passage = topic_result.passages[0]

    assert topic_result.status is TopicStatus.INCOMPLETE
    assert topic_result.reason == NO_EXCERPT_REASON
    assert passage.reuse is PassageReuse.METADATA_ONLY
    assert passage.access is SourceAccessState.AVAILABLE
    assert passage.excerpt is None
    assert passage.excerpt != ""
    assert passage.excerpt_code_points is None
    assert passage.excerpt_bytes is None
    assert passage.version == "1.0"
    assert passage.locator == "chapter 9"
    # The corpus does carry text for this record; the adapter must not turn it into a quote.
    assert SHADER_DECLARED_TEXT.strip() not in repr(result)
    assert result.usage.passage_bytes == 0


def test_inaccessible_record_keeps_metadata_and_shows_no_excerpt() -> None:
    """An inaccessible record is pinned with its metadata and no excerpt, beside a readable one."""
    result = _corpus_case().research(_request(_query(FIXTURE_TOPIC_TIMING)))

    topic_result = result.results[0]
    readable = _passage(result, "https://notes.example.test/games/frame-budget")
    unreadable = _passage(result, "https://notes.example.test/games/frame-pacing")

    assert topic_result.status is TopicStatus.PASSAGES
    assert topic_result.reason is None
    assert readable.excerpt is not None
    assert unreadable.access is SourceAccessState.UNAVAILABLE
    assert unreadable.reuse is PassageReuse.CITATION_ONLY
    assert unreadable.excerpt is None
    assert unreadable.excerpt_code_points is None
    assert unreadable.excerpt_bytes is None
    assert unreadable.version == "v0.9"
    assert unreadable.locator == "appendix A"
    assert INACCESSIBLE_DECLARED_TEXT.strip() not in repr(result)


def test_citation_only_reuse_is_returned_unchanged_and_not_upgraded() -> None:
    """Every pinned passage carries exactly the reuse its record declares (licence honesty)."""
    declared = {
        record.url: record.reuse for records in FIXTURE_TOPICS.values() for record in records
    }
    result = _corpus_case().research(
        _request(
            _query(FIXTURE_TOPIC_ASYNC),
            _query(FIXTURE_TOPIC_CUDA),
            _query(FIXTURE_TOPIC_TIMING),
        )
    )

    pinned = [passage for topic_result in result.results for passage in topic_result.passages]

    assert len(pinned) == 5
    for passage in pinned:
        assert passage.reuse is declared[passage.source_url]
    citation_only = _passage(result, "https://notes.example.test/backend/async/cancellation")
    assert citation_only.reuse is PassageReuse.CITATION_ONLY
    assert citation_only.reuse.allows_excerpt is True
    assert citation_only.reuse.allows_redistribution is False


def test_unknown_public_topic_is_not_found_with_a_reason() -> None:
    """A topic the corpus does not cover is NOT_FOUND with a reason and no invented source."""
    result = _corpus_case().research(_request(_query("Rust ownership")))

    topic_result = result.results[0]

    assert topic_result.status is TopicStatus.NOT_FOUND
    assert topic_result.reason == NO_SOURCE_REASON
    assert topic_result.passages == ()
    assert "https://" not in repr(topic_result)
    assert result.usage.sources == 0
    assert result.usage.passage_bytes == 0


def test_domain_hint_restricts_the_corpus_and_says_so() -> None:
    """A domain hint that excludes every source yields NOT_FOUND with the domain reason."""
    hinted = _corpus_case().research(_request(_query(FIXTURE_TOPIC_ASYNC, domain=TopicDomain.CUDA)))
    matching = _corpus_case().research(
        _request(_query(FIXTURE_TOPIC_ASYNC, domain=TopicDomain.BACKEND))
    )

    assert hinted.results[0].status is TopicStatus.NOT_FOUND
    assert hinted.results[0].reason == DOMAIN_MISMATCH_REASON
    assert hinted.results[0].passages == ()
    assert matching.results[0].status is TopicStatus.PASSAGES
    assert len(matching.results[0].passages) == 2


def test_topics_and_passages_are_ordered_by_casefolded_lexical_keys() -> None:
    """Results order topics and passages by casefolded keys, independent of request order."""
    request = _request(
        _query(FIXTURE_TOPIC_ASYNC),
        _query(FIXTURE_TOPIC_SHADERS),
        _query(FIXTURE_TOPIC_TIMING),
    )

    result = _corpus_case().research(request)
    topics = [topic_result.topic for topic_result in result.results]
    keys = [topic_result.topic.casefold() for topic_result in result.results]

    assert keys == sorted(keys)
    # `GPU` sorts before `Game` only under a case-sensitive comparison, so this order proves the
    # casefolded key rather than a raw string or locale-dependent one.
    assert topics == [FIXTURE_TOPIC_TIMING, FIXTURE_TOPIC_SHADERS, FIXTURE_TOPIC_ASYNC]
    assert topics != sorted(topics)
    passages = result.results[0].passages
    assert [passage_order_key(passage) for passage in passages] == sorted(
        passage_order_key(passage) for passage in passages
    )


def test_casefolded_label_spellings_are_one_topic() -> None:
    """Two spellings of one topic are one topic with two queries, not two results."""
    request = _request(
        _query(FIXTURE_TOPIC_CUDA.lower()),
        _query(FIXTURE_TOPIC_CUDA.upper()),
    )

    result = _corpus_case().research(request)

    assert request.topics == (FIXTURE_TOPIC_CUDA.lower(),)
    assert len(request.queries_for(FIXTURE_TOPIC_CUDA)) == 2
    assert [topic_result.topic for topic_result in result.results] == [FIXTURE_TOPIC_CUDA.lower()]
    assert result.usage.queries == 2
    assert result.usage.topics == 1


def test_ranking_puts_the_most_matched_passage_first_then_falls_back_to_titles() -> None:
    """A passage answering more queries ranks first, though its title sorts later."""
    corpus = _corpus(
        SYNTHETIC_TOPIC,
        _source(
            title="Zeta note about shared state only",
            url="https://docs.example.test/backend/zeta",
            summary="Overlapping scopes and shared state.",
            text="A scope owns the tasks it starts.\n",
            excerpt_start=0,
            excerpt_end=len("A scope owns the tasks it starts."),
        ),
        _source(
            title="Alpha note about cancellation and shared state",
            url="https://docs.example.test/backend/alpha",
            summary="Cancellation boundaries and shared state.",
        ),
    )
    adapter = _corpus_case(corpus)

    result = adapter.research(
        _request(
            _query(SYNTHETIC_TOPIC, context_terms=("shared",)),
            _query(SYNTHETIC_TOPIC, context_terms=("cancellation",)),
        )
    )

    passages = result.results[0].passages

    assert [passage.source_title for passage in passages] == [
        "Alpha note about cancellation and shared state",
        "Zeta note about shared state only",
    ]
    assert passages[0].matched_terms == (
        "cancellation",
        "overlap",
        "shared",
        "synthetic",
        "topic",
    )
    assert passages[1].matched_terms == ("overlap", "shared", "synthetic", "topic")


def test_equal_ranked_passages_are_ordered_by_casefolded_title() -> None:
    """Two passages with the same rank are ordered by casefolded title, not corpus order."""
    result = _corpus_case().research(_request(_query(FIXTURE_TOPIC_ASYNC)))

    titles = [passage.source_title for passage in result.results[0].passages]

    assert titles == [
        "Synthetic guide: async cancellation",
        "Synthetic reference: asyncio task groups",
    ]


def test_repeat_runs_and_reordered_queries_return_equal_results() -> None:
    """The adapter keeps no state: equal batches yield equal results whatever their order."""
    first = _request(_query(FIXTURE_TOPIC_ASYNC), _query(FIXTURE_TOPIC_TIMING))
    second = _request(_query(FIXTURE_TOPIC_TIMING), _query(FIXTURE_TOPIC_ASYNC))

    one = _corpus_case().research(first)
    other = _corpus_case().research(second)

    assert one == other
    assert _corpus_case().research(first) == one


def test_usage_reports_the_run_budget_it_consumed() -> None:
    """Usage counts the topics, queries, sources and excerpt bytes the run actually used."""
    result = _corpus_case().research(
        _request(_query(FIXTURE_TOPIC_ASYNC), _query(FIXTURE_TOPIC_TIMING))
    )

    measured = sum(
        passage.excerpt_bytes or 0
        for topic_result in result.results
        for passage in topic_result.passages
    )

    assert isinstance(result.usage, TopicResearchUsage)
    assert result.usage.topics == 2
    assert result.usage.queries == 2
    assert result.usage.sources == 4
    assert result.usage.passage_bytes == measured
    assert result.usage.passage_bytes > 0


@pytest.mark.parametrize("case", MALFORMED_CASES, ids=[case.label for case in MALFORMED_CASES])
def test_malformed_record_is_refused_with_a_typed_error(case: MalformedCase) -> None:
    """A record that cannot be read whole is refused, never skipped or partially used."""
    error = _refusal(lambda: FixtureTopicAcquisition(case.build()))

    assert error.kind is TopicRefusal.MALFORMED_RECORD
    assert error.code is ErrorCode.INVALID_DOCUMENT
    assert error.details == {"field": case.field}
    assert error.retryable is False


def test_shipped_corpus_is_validated_and_read_only() -> None:
    """The shipped corpus validates clean and cannot be extended by a caller."""
    adapter = FixtureTopicAcquisition()

    assert isinstance(adapter, TopicAcquisition)
    mutable = cast("dict[str, tuple[FixtureSource, ...]]", FIXTURE_TOPICS)
    with pytest.raises(TypeError):
        mutable["Injected topic"] = ()


def test_result_types_refuse_unpinnable_values() -> None:
    """A passage or result that breaks its own invariants is a programmer error, not a value."""
    result = _corpus_case().research(
        _request(_query(FIXTURE_TOPIC_ASYNC), _query(FIXTURE_TOPIC_TIMING))
    )
    topic_result = result.results[0]
    passage = topic_result.passages[0]
    assert passage.excerpt is not None
    assert passage.excerpt_bytes is not None
    assert passage.excerpt_code_points is not None

    unpinnable: tuple[Callable[[], object], ...] = (
        lambda: replace(passage, reuse=PassageReuse.METADATA_ONLY, excerpt=passage.excerpt),
        lambda: replace(passage, excerpt=passage.excerpt, excerpt_bytes=1),
        lambda: replace(
            passage,
            excerpt="y" * (MAX_PASSAGE_BYTES + 1),
            excerpt_code_points=MAX_PASSAGE_BYTES + 1,
            excerpt_bytes=MAX_PASSAGE_BYTES + 1,
        ),
        lambda: TopicResult(
            topic=topic_result.topic,
            status=TopicStatus.PASSAGES,
            reason=NO_SOURCE_REASON,
            passages=topic_result.passages,
        ),
        lambda: TopicResult(
            topic=topic_result.topic,
            status=TopicStatus.PASSAGES,
            passages=tuple(reversed(topic_result.passages)),
        ),
        lambda: TopicResult(topic=topic_result.topic, status=TopicStatus.INCOMPLETE),
        lambda: TopicResult(
            topic=topic_result.topic,
            status=TopicStatus.NOT_FOUND,
            reason=NO_SOURCE_REASON,
            passages=topic_result.passages,
        ),
        lambda: TopicResearchResult(
            results=tuple(reversed(result.results)),
            usage=result.usage,
        ),
    )

    for build in unpinnable:
        with pytest.raises(ValueError):
            build()


def test_public_batch_factory_refuses_private_and_over_budget_payloads() -> None:
    """The factory composes the field allowlist and the budget, refusing both."""
    private = _refusal(
        lambda: build_topic_request(
            [{"topic": FIXTURE_TOPIC_ASYNC, "learner_note": "Synthetic private note"}]
        )
    )
    over_budget = _refusal(
        lambda: build_topic_request(
            [
                {"topic": FIXTURE_TOPIC_ASYNC},
                {"topic": FIXTURE_TOPIC_CUDA},
                {"topic": FIXTURE_TOPIC_TIMING},
                {"topic": FIXTURE_TOPIC_SHADERS},
            ]
        )
    )
    accepted = build_topic_request([{"topic": FIXTURE_TOPIC_ASYNC, "domain": "backend"}])

    assert private.kind is TopicRefusal.PRIVATE_QUERY
    assert over_budget.kind is TopicRefusal.BUDGET_EXHAUSTED
    assert accepted.queries[0].policy_version == TOPIC_POLICY_VERSION
    assert accepted.queries[0].domain is TopicDomain.BACKEND
    assert len(accepted.queries[0].context_terms) <= MAX_CONTEXT_TERMS


def test_adapter_and_port_import_no_transport_provider_or_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Neither module imports a socket, client or provider, and a run works with sockets refused."""
    imported = _imported_modules(PORT_MODULE_PATH) | _imported_modules(ADAPTER_MODULE_PATH)
    offenders = sorted(
        name
        for name in imported
        if any(
            name == prefix or name.startswith(f"{prefix}.") for prefix in FORBIDDEN_IMPORT_PREFIXES
        )
    )

    def _refuse_socket(*args: object, **kwargs: object) -> None:
        raise AssertionError("the fixture adapter must not open a socket")

    monkeypatch.setattr(socket, "socket", _refuse_socket)
    result = _corpus_case().research(_request(_query(FIXTURE_TOPIC_ASYNC)))

    assert offenders == []
    assert result.results[0].status is TopicStatus.PASSAGES
    assert "urllib.parse" in imported
