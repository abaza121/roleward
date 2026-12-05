"""Deterministic, socket-free public passage adapter backed by a synthetic corpus.

This is the I1 implementation of the `TopicAcquisition` port (plan I1.18, Engine Spec section 4.2
`research_topic`, LKRES sections 4, 5 and 9; acceptance case LK-03). Plan section 5 chose option A
for acquisition: the milestone resolves a small committed corpus and refuses everything else, while
operational search transport stays with L1/L2. The adapter therefore has no resolver, no socket, no
HTTP client, no cookie, no credential, no model and no clock.

What the adapter does and does not do
------------------------------------
`FixtureTopicAcquisition.research` takes one validated public batch and answers each topic from the
corpus it holds, or raises the port's typed `TopicResearchError`. Every rule about what may cross
the port — the five approved public fields, the label-shaped privacy rule, the topic, query, source
and passage-byte budgets, the ordering of results — belongs to the port module
`roleward.engine.ports.topic_research` and is called here rather than restated, so a future
operational transport inherits exactly the same policy.

The adapter writes nothing: no file, no row, no cache, no log line carrying a passage. It also
keeps no state between calls, so the same batch always yields an equal result. Corpus records are
plain data with no validation of their own, so `__init__` validates the whole corpus once before any
query can reach a record. A malformed record is a typed `MALFORMED_RECORD` refusal and not a skip: a
record that cannot be read whole could only become a partial passage, and a partial passage is a
fabricated citation.

Rights and access are separate
------------------------------
A record says what its rights permit (`PassageReuse`) and whether it could be read
(`SourceAccessState`). The adapter returns exactly what the record declares and never upgrades it:
`CITATION_ONLY` stays citation-only, so `allows_redistribution` remains False downstream, and a
`METADATA_ONLY` or `UNAVAILABLE` record pins metadata with `excerpt=None` even when the fixture
carries text for it. That last case is the point of the fixture corpus: it proves the excerpt is
dropped by the access rule and not merely absent from the data (LK-03).

Synthetic corpus only
---------------------
Every shipped host is under the reserved `.test` TLD, which never resolves, and every title,
publisher, locator and sentence is invented for this repository. The adapter refuses any record
whose URL is not https under `.test`, so a fixture cannot name a real site, and no test here reads a
real document or carries personal data.

Deterministic and local
-----------------------
A query matches a source when the source is filed under the query's casefolded topic and every
context term occurs in the source's public metadata or passage text. Candidates are ranked by how
many query terms all their answered queries matched and then ordered by `passage_order_key`, which
casefolds; `str.casefold` is locale-independent, so neither the match nor the order depends on a
machine's locale, and results compare equal between runs. Nothing is fetched, generated or inferred:
a topic the corpus does not cover is `NOT_FOUND` with a reason, and a topic whose sources may not
show text is `INCOMPLETE` with a reason (LKRES section 5 "no invented source matches").

What an operator still needs before real search
----------------------------------------------
An allowlisted search provider, per-query and per-run cost accounting, timeouts, rights review of
every source, robots and terms compliance, deduplication across redirects and content hashes,
authority and version evaluation, and deletion of expired records. None of that is implemented or
implied here; the acceptance for it remains L1/L2.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Final
from urllib.parse import urlsplit

from roleward.engine.contracts.sources import SourceAccessState
from roleward.engine.ports.topic_research import (
    BUDGET_EXHAUSTED_MESSAGE,
    MALFORMED_RECORD_MESSAGE,
    PassageReuse,
    PublicTopicQuery,
    TopicDomain,
    TopicPassage,
    TopicRefusal,
    TopicResearchError,
    TopicResearchRequest,
    TopicResearchResult,
    TopicResearchUsage,
    TopicResult,
    TopicStatus,
    normalise_topic_label,
    passage_order_key,
    require_passage_budget,
)

#: Safe text a topic with no permitted source carries (LKRES section 5).
NO_SOURCE_REASON: Final[str] = (
    "no permitted synthetic source covers this public topic, so nothing is reported for it"
)

#: Safe text a topic carries when only its domain hint excluded every source.
DOMAIN_MISMATCH_REASON: Final[str] = (
    "the permitted synthetic sources for this topic belong to another domain than the one the "
    "query hinted, so nothing is reported for it"
)

#: Safe text a topic whose sources may show no excerpt carries (LK-03).
NO_EXCERPT_REASON: Final[str] = (
    "the matching sources are inaccessible or metadata-only, so they are reported without an "
    "excerpt and the topic stays uncovered"
)

#: Capture time of the first shipped corpus version, replayed instead of reading a clock.
FIXTURE_RETRIEVED_AT: Final[datetime] = datetime(2026, 2, 3, 9, 30, tzinfo=UTC)

#: Capture time of the revised corpus version, so a version is visibly pinned to its own date.
REVISED_FIXTURE_RETRIEVED_AT: Final[datetime] = datetime(2026, 3, 10, 8, 15, tzinfo=UTC)

#: Reserved second-level suffix every synthetic fixture host ends with (RFC 2606).
SYNTHETIC_HOST_SUFFIX: Final[str] = ".test"

#: Word runs a lexical match compares; underscore is a separator, not a word character.
_WORD_PATTERN: Final[re.Pattern[str]] = re.compile(r"[^\W_]+", re.UNICODE)
#: Public topic labels of the shipped corpus.
FIXTURE_TOPIC_ASYNC: Final[str] = "Python async tasks"
FIXTURE_TOPIC_CUDA: Final[str] = "CUDA memory coalescing"
FIXTURE_TOPIC_TIMING: Final[str] = "Game loop timing"
FIXTURE_TOPIC_SHADERS: Final[str] = "GPU shader permutations"

#: Synthetic passage text of the open-licence async reference.
ASYNC_OPEN_TEXT: Final[str] = (
    "A task group runs its child tasks inside one structured scope. If any child raises, the group "
    "cancels its siblings and re-raises the failures together as an exception group. Callers "
    "therefore handle one failure boundary instead of tracking tasks by hand.\n"
)

#: The passage a citation may quote from the open-licence async reference.
ASYNC_OPEN_EXCERPT: Final[str] = "A task group runs its child tasks inside one structured scope."

#: Synthetic passage text of the citation-only async guide.
ASYNC_CITATION_TEXT: Final[str] = (
    "Cancellation is cooperative: a coroutine only stops where it awaits or checks. Shielded work "
    "keeps running past a cancelled parent, which is why a shield is a deliberate lifetime choice "
    "and not a default.\n"
)

#: The passage a citation may quote from the citation-only async guide.
ASYNC_CITATION_EXCERPT: Final[str] = (
    "Cancellation is cooperative: a coroutine only stops where it awaits or checks."
)

#: Synthetic passage text with multi-byte characters, so byte and code-point counts differ.
CUDA_TEXT: Final[str] = (
    "Coalesced access reads neighbouring words in one transaction. A naïve strided walk, as in a "
    "résumé of column-major layout, spends one transaction per element.\n"
)

#: The passage a citation may quote from the CUDA reference.
#:
#: It carries multi-byte characters on purpose, so the pinned code-point and UTF-8 byte counts
#: differ and a test can prove which one the byte ceiling is measured in.
CUDA_EXCERPT: Final[str] = (
    "Coalesced access reads neighbouring words in one transaction. A naïve strided walk, as in a "
    "résumé of column-major layout, spends one transaction per element."
)

#: Synthetic passage text of the citation-only frame-timing guide.
TIMING_TEXT: Final[str] = (
    "A frame budget is the wall time one frame may spend. Fixed-step simulation keeps the "
    "simulation stable when the render rate varies.\n"
)

#: The passage a citation may quote from the frame-timing guide.
TIMING_EXCERPT: Final[str] = "A frame budget is the wall time one frame may spend."

#: Text a metadata-only record carries and the adapter must never return.
SHADER_DECLARED_TEXT: Final[str] = (
    "Permutation count grows with every shader feature flag, so a build matrix needs a budget.\n"
)

#: Text an inaccessible record carries and the adapter must never return.
INACCESSIBLE_DECLARED_TEXT: Final[str] = (
    "A members-only note about frame pacing that the corpus could not read.\n"
)


@dataclass(frozen=True, slots=True)
class FixtureSource:
    """One synthetic source version of the corpus, as plain data.

    The type validates nothing on purpose. The adapter is the boundary that proves a record is
    readable, so a test can build a deliberately malformed record and receive the port's typed
    `MALFORMED_RECORD` refusal instead of a constructor error that never reaches the adapter.

    Attributes:
        title: Human-readable title of this source version.
        publisher: Publisher or site name when the record names one, otherwise `None`.
        url: Synthetic https locator under the reserved `.test` TLD.
        domain: Fixture family the source belongs to (LKRES section 10).
        topics: Public topic labels the source is filed under, already normalised.
        summary: Public metadata the lexical match may read without quoting the source.
        retrieved_at: Capture time of this version; must carry a timezone.
        version: Version of the source this record pins.
        locator: Page or section locator of the passage inside the source.
        reuse: Rights the record declares (IDD section 4.3).
        access: Whether the record's content could be read.
        text: Full synthetic passage text, or `None` when the record carries none. It is read only
            when `reuse` and `access` both permit an excerpt.
        excerpt_start: Zero-based code-point offset of the cited passage inside `text`.
        excerpt_end: Exclusive code-point end offset of the cited passage inside `text`.
    """

    title: str
    url: str
    domain: TopicDomain
    topics: tuple[str, ...]
    summary: str
    retrieved_at: datetime
    version: str
    locator: str
    reuse: PassageReuse
    access: SourceAccessState
    publisher: str | None = None
    text: str | None = None
    excerpt_start: int | None = None
    excerpt_end: int | None = None


def _span(text: str, excerpt: str) -> tuple[int, int]:
    """Return the exact code-point span of one excerpt inside its fixture text.

    Args:
        text: Full synthetic passage text.
        excerpt: Passage the fixture cites from it.

    Returns:
        The zero-based start and exclusive end offsets, so no shipped record can cite text it does
        not contain.
    """
    start = text.index(excerpt)
    return start, start + len(excerpt)


_ASYNC_OPEN_SPAN: Final[tuple[int, int]] = _span(ASYNC_OPEN_TEXT, ASYNC_OPEN_EXCERPT)
_ASYNC_CITATION_SPAN: Final[tuple[int, int]] = _span(ASYNC_CITATION_TEXT, ASYNC_CITATION_EXCERPT)
_CUDA_SPAN: Final[tuple[int, int]] = _span(CUDA_TEXT, CUDA_EXCERPT)
_TIMING_SPAN: Final[tuple[int, int]] = _span(TIMING_TEXT, TIMING_EXCERPT)

#: The synthetic corpus, keyed by the public topic label it answers.
#:
#: The mapping is read-only and the adapter validates it once, so no call can add, replace or remove
#: a record: the adapter cannot write authoritative state, and a test can rely on it staying still.
FIXTURE_TOPICS: Final[Mapping[str, tuple[FixtureSource, ...]]] = MappingProxyType(
    {
        FIXTURE_TOPIC_ASYNC: (
            FixtureSource(
                title="Synthetic reference: asyncio task groups",
                publisher="Example Docs",
                url="https://docs.example.test/backend/asyncio/task-groups",
                domain=TopicDomain.BACKEND,
                topics=(FIXTURE_TOPIC_ASYNC,),
                summary="Structured concurrency: task groups, cancellation and exception groups.",
                retrieved_at=FIXTURE_RETRIEVED_AT,
                version="2026.01",
                locator="section 4.2, page 3",
                reuse=PassageReuse.OPEN_LICENCE,
                access=SourceAccessState.AVAILABLE,
                text=ASYNC_OPEN_TEXT,
                excerpt_start=_ASYNC_OPEN_SPAN[0],
                excerpt_end=_ASYNC_OPEN_SPAN[1],
            ),
            FixtureSource(
                title="Synthetic guide: async cancellation",
                publisher="Example Notes",
                url="https://notes.example.test/backend/async/cancellation",
                domain=TopicDomain.BACKEND,
                topics=(FIXTURE_TOPIC_ASYNC,),
                summary="Cooperative cancellation, shielded work and structured scope lifetimes.",
                retrieved_at=REVISED_FIXTURE_RETRIEVED_AT,
                version="v1.4",
                locator="section 2.1",
                reuse=PassageReuse.CITATION_ONLY,
                access=SourceAccessState.AVAILABLE,
                text=ASYNC_CITATION_TEXT,
                excerpt_start=_ASYNC_CITATION_SPAN[0],
                excerpt_end=_ASYNC_CITATION_SPAN[1],
            ),
        ),
        FIXTURE_TOPIC_CUDA: (
            FixtureSource(
                title="Synthetic reference: coalesced memory access",
                publisher="Example Docs",
                url="https://docs.example.test/cuda/memory/coalescing",
                domain=TopicDomain.CUDA,
                topics=(FIXTURE_TOPIC_CUDA,),
                summary="Transaction shape, strided access and occupancy of coalesced reads.",
                retrieved_at=FIXTURE_RETRIEVED_AT,
                version="3.2",
                locator="chapter 5, page 41",
                reuse=PassageReuse.OPEN_LICENCE,
                access=SourceAccessState.AVAILABLE,
                text=CUDA_TEXT,
                excerpt_start=_CUDA_SPAN[0],
                excerpt_end=_CUDA_SPAN[1],
            ),
        ),
        FIXTURE_TOPIC_TIMING: (
            FixtureSource(
                title="Synthetic guide: frame budgets",
                publisher="Example Notes",
                url="https://notes.example.test/games/frame-budget",
                domain=TopicDomain.GAME_ENGINEERING,
                topics=(FIXTURE_TOPIC_TIMING,),
                summary="Frame budgets, fixed-step simulation and variable render rates.",
                retrieved_at=REVISED_FIXTURE_RETRIEVED_AT,
                version="v2.0",
                locator="section 3",
                reuse=PassageReuse.CITATION_ONLY,
                access=SourceAccessState.AVAILABLE,
                text=TIMING_TEXT,
                excerpt_start=_TIMING_SPAN[0],
                excerpt_end=_TIMING_SPAN[1],
            ),
            FixtureSource(
                title="Synthetic handbook: frame pacing notes",
                url="https://notes.example.test/games/frame-pacing",
                domain=TopicDomain.GAME_ENGINEERING,
                topics=(FIXTURE_TOPIC_TIMING,),
                summary="Members-only frame pacing notes the corpus could not read.",
                retrieved_at=FIXTURE_RETRIEVED_AT,
                version="v0.9",
                locator="appendix A",
                reuse=PassageReuse.CITATION_ONLY,
                access=SourceAccessState.UNAVAILABLE,
                text=INACCESSIBLE_DECLARED_TEXT,
            ),
        ),
        FIXTURE_TOPIC_SHADERS: (
            FixtureSource(
                title="Synthetic handbook: shader permutations",
                publisher="Example Press",
                url="https://books.example.test/games/shader-permutations",
                domain=TopicDomain.CUDA,
                topics=(FIXTURE_TOPIC_SHADERS,),
                summary="Permutation growth, build matrices and feature flags for shaders.",
                retrieved_at=FIXTURE_RETRIEVED_AT,
                version="1.0",
                locator="chapter 9",
                reuse=PassageReuse.METADATA_ONLY,
                access=SourceAccessState.AVAILABLE,
                text=SHADER_DECLARED_TEXT,
            ),
        ),
    }
)


class FixtureTopicAcquisition:
    """Answers a validated public batch from one frozen synthetic corpus.

    Construction validates the whole corpus once with `_validated_index`, so a malformed record
    stops the adapter before it can answer anything and can never be skipped or partially used.
    `research` is then a pure function of the corpus and the batch: no clock, no state, no socket.

    Attributes:
        _index: Read-only corpus keyed by casefolded public topic label.
    """

    def __init__(self, corpus: Mapping[str, Sequence[FixtureSource]] | None = None) -> None:
        """Validate one corpus and index it by casefolded topic label.

        Args:
            corpus: Synthetic corpus keyed by public topic label; `None` uses `FIXTURE_TOPICS`.

        Raises:
            TopicResearchError: With kind `MALFORMED_RECORD` when a topic label is not normalised,
                two labels casefold to the same topic, an entry has no sources, a record is not a
                `FixtureSource`, a provenance field is blank, the URL is not an https `.test`
                locator, an enum member is missing, the retrieval date is naive, the topic list is
                empty or does not include the label the record is filed under, two sources of one
                topic share a URL, or a record that may show an excerpt declares no usable span.
        """
        self._index: Mapping[str, tuple[FixtureSource, ...]] = _validated_index(
            FIXTURE_TOPICS if corpus is None else corpus
        )

    def research(self, request: TopicResearchRequest, /) -> TopicResearchResult:
        """Answer every topic of one validated public batch from the frozen corpus.

        Args:
            request: Public batch, already bounded by the port's topic and query budgets.

        Returns:
            One result per topic in casefolded topic order, plus the run's usage.

        Raises:
            TopicResearchError: With kind `BUDGET_EXHAUSTED` when a topic matches more sources than
                its result limit allows or a permitted excerpt is over `MAX_PASSAGE_BYTES`, and kind
                `MALFORMED_RECORD` when a record's declared span cannot be read. No partial result
                is returned in either case.
        """
        results = tuple(
            self._topic_result(topic, request.queries_for(topic)) for topic in request.topics
        )
        usage = TopicResearchUsage(
            topics=len(results),
            queries=len(request.queries),
            sources=sum(len(result.passages) for result in results),
            passage_bytes=sum(
                passage.excerpt_bytes or 0 for result in results for passage in result.passages
            ),
        )
        return TopicResearchResult(results=results, usage=usage)

    def _topic_result(self, topic: str, queries: tuple[PublicTopicQuery, ...]) -> TopicResult:
        """Answer one topic from its matching sources.

        Args:
            topic: Public topic label, as the batch spelled it.
            queries: Queries of this topic; the request proved at least one and a shared limit.

        Returns:
            The topic's pinned passages in `passage_order_key` order with an honest status.

        Raises:
            TopicResearchError: With kind `BUDGET_EXHAUSTED` when more sources match than the
                topic's result limit allows, or when a permitted excerpt is over the passage byte
                ceiling. The run stops rather than returning a narrowed or shortened result.
        """
        limit = queries[0].result_limit
        matched: list[tuple[FixtureSource, tuple[str, ...]]] = []
        for source in self._index.get(topic.casefold(), ()):
            terms = _matched_terms(source, queries)
            if terms is not None:
                matched.append((source, terms))
        if len(matched) > limit:
            raise TopicResearchError(
                TopicRefusal.BUDGET_EXHAUSTED,
                BUDGET_EXHAUSTED_MESSAGE,
                details={"field": "sources", "limit": limit},
            )
        passages = tuple(
            sorted((_pin(source, terms) for source, terms in matched), key=passage_order_key)
        )
        status, reason = _outcome(queries, passages)
        return TopicResult(topic=topic, status=status, passages=passages, reason=reason)


def _validated_index(
    corpus: Mapping[str, Sequence[FixtureSource]],
) -> Mapping[str, tuple[FixtureSource, ...]]:
    """Validate one corpus whole and index it by casefolded topic label.

    Args:
        corpus: Candidate corpus keyed by public topic label.

    Returns:
        A read-only mapping from casefolded label to the topic's validated records.

    Raises:
        TopicResearchError: With kind `MALFORMED_RECORD` for any defect `_require_well_formed`
            refuses, a blank or not-normalised label, two labels that casefold alike, an entry with
            no sources, or two sources of one topic that share a URL. Validation is whole-corpus, so
            a defective record cannot hide until a query happens to touch it.
    """
    index: dict[str, tuple[FixtureSource, ...]] = {}
    for label, sources in corpus.items():
        if type(label) is not str or not label.strip():
            raise _malformed("topic")
        if not label.isprintable() or normalise_topic_label(label) != label:
            raise _malformed("topic")
        key = label.casefold()
        if key in index:
            raise _malformed("topic")
        records = tuple(sources)
        if not records:
            raise _malformed("sources")
        for record in records:
            _require_well_formed(label, record)
        urls = [record.url.casefold() for record in records]
        if len(set(urls)) != len(urls):
            # LKRES section 4 step 4 requires deduplication, so a repeated URL is a corpus defect
            # rather than two passages a caller would have to reconcile.
            raise _malformed("sources")
        index[key] = records
    return MappingProxyType(index)


def _require_well_formed(label: str, record: FixtureSource) -> None:
    """Prove one corpus record is readable before any query can use it.

    Args:
        label: Topic label the record is filed under.
        record: Candidate corpus record.

    Raises:
        TopicResearchError: With kind `MALFORMED_RECORD` naming the first field that breaks the
            record contract. The checks are deliberately shape checks: a blank provenance field, a
            non-synthetic URL, a missing enum member, a naive date, an unreadable topic list or a
            declared span that does not address non-blank text.
    """
    if type(record) is not FixtureSource:
        raise _malformed("sources")
    for name in ("title", "summary", "version", "locator"):
        value = getattr(record, name)
        if type(value) is not str or not value.strip():
            raise _malformed(name)
    if record.publisher is not None and (
        type(record.publisher) is not str or not record.publisher.strip()
    ):
        raise _malformed("publisher")
    if type(record.url) is not str or not _is_synthetic_url(record.url):
        raise _malformed("url")
    if type(record.domain) is not TopicDomain:
        raise _malformed("domain")
    if type(record.reuse) is not PassageReuse:
        raise _malformed("reuse")
    if type(record.access) is not SourceAccessState:
        raise _malformed("access")
    if type(record.retrieved_at) is not datetime or record.retrieved_at.utcoffset() is None:
        raise _malformed("retrieved_at")
    _require_declared_topics(label, record)
    if record.reuse.allows_excerpt and record.access is SourceAccessState.AVAILABLE:
        _require_declared_excerpt(record)


def _require_declared_topics(label: str, record: FixtureSource) -> None:
    """Prove a record's topic list is normalised and includes the label it is filed under.

    Args:
        label: Topic label the record is filed under.
        record: Candidate corpus record.

    Raises:
        TopicResearchError: With kind `MALFORMED_RECORD` when the topic list is empty, holds a
            blank or not-normalised label, or omits the label the record answers. A record that is
            returned for a topic it does not declare would be a fabricated coverage claim.
    """
    if type(record.topics) is not tuple or not record.topics:
        raise _malformed("topics")
    for topic in record.topics:
        if type(topic) is not str or not topic.strip():
            raise _malformed("topics")
        if not topic.isprintable() or normalise_topic_label(topic) != topic:
            raise _malformed("topics")
    if label.casefold() not in {topic.casefold() for topic in record.topics}:
        raise _malformed("topics")


def _require_declared_excerpt(record: FixtureSource) -> None:
    """Prove a record that may show an excerpt declares a readable span of text.

    Args:
        record: Candidate corpus record whose reuse and access both permit an excerpt.

    Raises:
        TopicResearchError: With kind `MALFORMED_RECORD` when the text is missing, not encodable as
            UTF-8, the offsets are not integers, the span is outside the text or not ordered, or the
            cited slice is blank. A record that would yield a blank or out-of-range quote is refused
            rather than repaired.
    """
    text = record.text
    if type(text) is not str or not text:
        raise _malformed("text")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise _malformed("text") from error
    start, end = record.excerpt_start, record.excerpt_end
    if type(start) is not int or type(end) is not int:
        raise _malformed("excerpt")
    if start < 0 or end > len(text) or start >= end:
        raise _malformed("excerpt")
    if not text[start:end].strip():
        raise _malformed("excerpt")


def _is_synthetic_url(url: str) -> bool:
    """Report whether one URL is an https locator under the reserved `.test` TLD.

    Args:
        url: Candidate fixture locator.

    Returns:
        True only for an https URL with a multi-label host ending in `.test`, so a fixture can never
        name a real site and the corpus stays synthetic by construction.
    """
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username is not None or parts.password is not None:
        return False
    host = (parts.hostname or "").casefold()
    return host.endswith(SYNTHETIC_HOST_SUFFIX) and len(host) > len(SYNTHETIC_HOST_SUFFIX)


def _haystack(record: FixtureSource) -> str:
    """Return the one casefolded public text a query is matched against.

    Args:
        record: Corpus record being considered.

    Returns:
        Title, publisher, summary, declared topics and passage text joined and casefolded. The text
        is part of the match even when it may not be quoted, because a lexical search reads a source
        and a citation rule decides what may be shown.
    """
    parts = [record.title, record.summary, *record.topics]
    if record.publisher is not None:
        parts.append(record.publisher)
    if record.text is not None:
        parts.append(record.text)
    return " ".join(parts).casefold()


def _matched_terms(
    record: FixtureSource, queries: tuple[PublicTopicQuery, ...]
) -> tuple[str, ...] | None:
    """Return the casefolded query terms one source matched, or `None` when no query matched it.

    Args:
        record: Corpus record being considered.
        queries: Queries of the record's topic, in the order the batch supplied them.

    Returns:
        Every term any answered query matched, sorted and deduplicated, or `None` when no query of
        the topic was answered. A query's context terms narrow it as a conjunction, so a record that
        lacks one of them does not answer that query; a record that answers several queries of the
        topic collects their terms, which is what ranks it above a weaker match.
    """
    haystack = _haystack(record)
    matched: set[str] = set()
    answered = False
    for query in queries:
        if query.domain is not None and query.domain is not record.domain:
            continue
        context = tuple(term.casefold() for term in query.context_terms)
        if not all(term in haystack for term in context):
            continue
        answered = True
        # Every query the record answers contributes its terms, so a source that satisfies two of a
        # topic's queries outranks one that satisfies a single query.
        matched.update(term for term in (*_tokens(query.topic), *context) if term in haystack)
    return tuple(sorted(matched)) if answered else None


def _tokens(text: str) -> tuple[str, ...]:
    """Split one query label into the casefolded word tokens a lexical match compares.

    Args:
        text: Public topic label.

    Returns:
        Casefolded alphanumeric runs of two or more characters, so a one-letter token cannot match
        every source and a label's punctuation cannot become a term.
    """
    return tuple(token.casefold() for token in _WORD_PATTERN.findall(text) if len(token) > 1)


def _outcome(
    queries: tuple[PublicTopicQuery, ...], passages: tuple[TopicPassage, ...]
) -> tuple[TopicStatus, str | None]:
    """Decide one topic's status and the reason it needs, if any.

    Args:
        queries: Queries of the topic, used to tell "no source at all" from "no source in the hinted
            domain".
        passages: Pinned passages of the topic, possibly empty.

    Returns:
        The status and its reason: `PASSAGES` with none when a passage carries an excerpt,
        `INCOMPLETE` when sources matched but none may show text, and `NOT_FOUND` when nothing
        matched, naming the domain rule when a hint excluded the corpus (LK-03, LKRES section 5).
    """
    if any(passage.excerpt is not None for passage in passages):
        return TopicStatus.PASSAGES, None
    if passages:
        return TopicStatus.INCOMPLETE, NO_EXCERPT_REASON
    if any(query.domain is not None for query in queries):
        return TopicStatus.NOT_FOUND, DOMAIN_MISMATCH_REASON
    return TopicStatus.NOT_FOUND, NO_SOURCE_REASON


def _pin(record: FixtureSource, matched_terms: tuple[str, ...]) -> TopicPassage:
    """Pin one record's passage, keeping its declared reuse and dropping what it may not show.

    Args:
        record: Validated corpus record that matched at least one query.
        matched_terms: Casefolded terms the record matched, for inspection of the result.

    Returns:
        The pinned passage: content with its exact excerpt and both counts when the record permits
        one, otherwise metadata with `excerpt=None` (LK-03).

    Raises:
        TopicResearchError: With kind `BUDGET_EXHAUSTED` when the excerpt is over
            `MAX_PASSAGE_BYTES` — refused, never shortened — and kind `MALFORMED_RECORD` when a
            record that passed construction still cannot yield its declared span.
    """
    excerpt: str | None = None
    code_points: int | None = None
    measured: int | None = None
    if record.reuse.allows_excerpt and record.access is SourceAccessState.AVAILABLE:
        excerpt = _declared_excerpt(record)
        measured = require_passage_budget(excerpt)
        code_points = len(excerpt)
    return TopicPassage(
        source_title=record.title,
        publisher=record.publisher,
        source_url=record.url,
        locator=record.locator,
        version=record.version,
        retrieved_at=record.retrieved_at,
        reuse=record.reuse,
        access=record.access,
        excerpt=excerpt,
        excerpt_code_points=code_points,
        excerpt_bytes=measured,
        matched_terms=matched_terms,
    )


def _declared_excerpt(record: FixtureSource) -> str:
    """Return the exact passage a permitted record declares.

    Args:
        record: Corpus record whose reuse and access permit an excerpt.

    Returns:
        The declared slice of the record's text.

    Raises:
        TopicResearchError: With kind `MALFORMED_RECORD` when the declared text or span is missing,
            which construction already refuses; the check is repeated so a future caller that builds
            a record another way cannot reach a partial quote.
    """
    text, start, end = record.text, record.excerpt_start, record.excerpt_end
    if text is None or start is None or end is None:
        raise _malformed("excerpt")
    return text[start:end]


def _malformed(field: str) -> TopicResearchError:
    """Build the refusal for a corpus record the adapter cannot read whole.

    Args:
        field: Which record field failed, so a fixture's author can correct it.

    Returns:
        The failure to raise at the call site; it names the field and never the record's text.
    """
    return TopicResearchError(
        TopicRefusal.MALFORMED_RECORD,
        MALFORMED_RECORD_MESSAGE,
        details={"field": field},
    )
