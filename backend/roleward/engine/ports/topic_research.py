"""The provider-neutral public passage acquisition seam the engine depends on.

Engine Spec section 4.2 gives `research_topic` the inputs "missing skill, version, budget" and the
outputs "retrieved source metadata, source spans, unresolved topics; no fabricated links". LKRES
sections 4 and 5 split that work into `search_sources` (validated queries, result limit, provider
provenance) and `fetch_extract_source` (approved locator, access and size limits, actual snapshot,
spans and reuse status), and LKRES section 9 fixes the provisional budget: "up to 3 public queries,
5 fetched sources and 3 missing topics per research run". This module is the seam for exactly that
work and nothing else: a validated public query batch goes in, and either pinned passages come back
for each topic or the caller receives one typed refusal it can turn into an unresolved topic.

Public-only requests
--------------------
LKRES section 4 step 3 requires public-safe queries that "do not include candidate names, CV
excerpts, employer-private materials, private notes or submitted answers"; section 6 repeats that
"search queries are public-safe even if the user's original question contains personal
information"; LK-06 is the acceptance case for blocking private data in a proposed query. A
`PublicTopicQuery` therefore carries five fields and no others: a normalised topic or skill label,
optional public context terms, a domain hint, a result limit and a policy marker. There is no field
for a candidate, an employer, a note, an answer or a scope, and `build_public_query` refuses a
mapping that names one with `PRIVATE_QUERY` before a request object exists, so a private field
cannot cross the port by being ignored. A label-shaped rule backs the field set: a control character
or a label running past `MAX_TOPIC_LABEL_CHARS` is refused as private content, because a public
label is one short line and a pasted CV excerpt is not.

Pinned results, not search hits
-------------------------------
A `TopicPassage` pins what a citation needs and can be checked against later: the source title and
publisher, the canonical https locator, the page or section locator, the source version and
retrieval date, the reuse the source permits, the access state, and the exact excerpt with both its
code-point and UTF-8 byte counts. An inaccessible or metadata-only source pins metadata and **no
excerpt**: the field is `None`, never an empty string pretending to be a quote (LK-03, LKRES section
4 step 7, IDD section 4.3). Coverage honesty follows from the same rule, so a topic whose sources
yield no permitted excerpt is `INCOMPLETE` with a reason and a topic with no permitted source is
`NOT_FOUND` with a reason; nothing here invents a passage, a source or a URL.

Budgets
-------
Engine Spec section 4.4 and LKRES section 9 fix the provisional research defaults: at most three
missing topics per run, three queries per topic and five fetched sources per topic. This module adds
one passage byte ceiling, because Engine Spec section 4.4 also forbids silent truncation: a passage
that does not fit is refused, never shortened, so the text the learner later cites is the text the
source produced. Exceeding any budget raises `BUDGET_EXHAUSTED` and stops the run instead of
returning a quietly narrowed result, so a caller can narrow its query and retry rather than believe
it received complete coverage.

Deterministic and local
-----------------------
`passage_order_key` is the one ordering rule: most query terms matched first, then the casefolded
title, page locator and version. Case folding is Python's locale-independent `str.casefold`, so the
order does not depend on a machine's locale; topic order is the casefolded topic label.
`TopicResult` and `TopicResearchResult` reject a value whose entries are out of order, so an adapter
cannot return a set-like or dict-like order by accident. Nothing here reads a clock, opens a socket,
calls a model or keeps state between calls; I1 ships the frozen fixture adapter in
`roleward.adapters.topic_fixtures` and operational search transport stays with L1/L2.

Licence honesty
---------------
`PassageReuse` is the reuse the source actually permits. `CITATION_ONLY` allows a passage to be
shown and stored with its citation and never allows redistribution, so the adapter returns exactly
the declared reuse and `allows_redistribution` is the single check a later exporter needs; nothing
here upgrades citation-only material. `METADATA_ONLY` permits no excerpt at all, whatever an adapter
holds, and `TopicPassage` refuses a value that pairs it with text.

Independence
------------
The port imports only the standard library, `roleward.engine.contracts` and the D-06 error model. It
deliberately has no dependency on `roleward.engine.ports.model_gateway` (retrieval is not
generation) or on `roleward.engine.ports.source_acquisition` (a job-advert locator and a public
topic are different sources with different rights, and a passage URL is display provenance this
seam never resolves). No retry, cache, credential or transport exists here: one call is one attempt
at one bounded batch of public queries.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import ClassVar, Final, Protocol, cast, runtime_checkable

from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.sources import SourceAccessState
from roleward.engine.runtime.errors import ErrorDetails, ProviderFailure

#: Encoding the excerpt byte count is measured in, matching the stored-source contract.
TEXT_ENCODING: Final[str] = "utf-8"

#: Most missing topics one research run may carry (Engine Spec section 4.4; LKRES section 9).
MAX_TOPICS_PER_RUN: Final[int] = 3

#: Most public queries one topic may carry (Engine Spec section 4.4; LKRES section 9).
MAX_QUERIES_PER_TOPIC: Final[int] = 3

#: Most permitted sources one topic may pin (Engine Spec section 4.4; LKRES section 9).
MAX_SOURCES_PER_TOPIC: Final[int] = 5

#: Ceiling for one pinned excerpt, in UTF-8 bytes, and never applied by truncation.
#:
#: LKRES section 6 allocates 800 passage tokens per turn, so a cited passage is a few kilobytes and
#: not a document; 4 KiB keeps a passage inside that allotment with room for the citation around it.
#: An excerpt over the ceiling is refused so the text a learner sees is always the source's own.
MAX_PASSAGE_BYTES: Final[int] = 4 * 1024

#: Ceiling for one public topic or skill label, in characters.
MAX_TOPIC_LABEL_CHARS: Final[int] = 80

#: Most optional public context terms one query may carry.
MAX_CONTEXT_TERMS: Final[int] = 3

#: Ceiling for one public context term, in characters.
MAX_CONTEXT_TERM_CHARS: Final[int] = 48

#: The acquisition policy version every request carries.
#:
#: A caller states the policy it was written against, so a later change to the public field set or
#: the budgets cannot reinterpret an existing caller's request silently (LKRES section 9 "usage and
#: cost when supplied"; the pack contract records its policy the same way).
TOPIC_POLICY_VERSION: Final[str] = "topic-acquisition:v1"

#: The complete set of fields a public query may carry (LKRES section 4 step 3; LK-06).
#:
#: It is the allowlist `build_public_query` enforces. Adding a field is a policy version event,
#: because a new field is a new way for content to cross the port.
PUBLIC_QUERY_FIELDS: Final[frozenset[str]] = frozenset(
    {"topic", "context_terms", "domain", "result_limit", "policy_version"}
)

#: Safe text a query carrying a field outside `PUBLIC_QUERY_FIELDS` carries.
#:
#: It names the rule and never echoes the offending key or value: both are caller-supplied text, and
#: a private field's value must not become reachable through an error (LK-06, D-06).
PRIVATE_QUERY_MESSAGE: Final[str] = (
    "a public topic query may carry only the approved public fields: a topic label, public "
    "context terms, a domain hint, a result limit and a policy version, so it is refused "
    "before it can reach a provider"
)

#: Safe text a query whose public fields are shaped wrongly carries.
INVALID_QUERY_MESSAGE: Final[str] = (
    "the public topic query is not usable as submitted; its labels must already be normalised and "
    "its limit and policy version must be inside the documented bounds"
)

#: Safe text a run that asked for more than its budget carries.
BUDGET_EXHAUSTED_MESSAGE: Final[str] = (
    "the run asks for more topics, queries, sources or excerpt bytes than the research budget "
    "allows; nothing was returned, so narrow the request instead of reading a narrowed answer"
)

#: Safe text a fixture record that breaks its own contract carries.
MALFORMED_RECORD_MESSAGE: Final[str] = (
    "an acquisition record is malformed, so this run returns no passage; a record that cannot be "
    "read whole is refused rather than skipped or repaired"
)


class TopicDomain(StrEnum):
    """Public fixture domain a topic belongs to (LKRES section 10; plan section 5).

    LKRES section 10 names the frozen corpus families: "the existing backend, CUDA and
    game-engineering fixture domains". The hint lets a caller say which family it means instead of
    relying on a provider's idea of a topic, and it stays a closed vocabulary because a free-form
    domain string would be one more channel for private text.

    Attributes:
        BACKEND: Server-side and web-backend material, for example async task handling.
        CUDA: GPU programming material, for example memory coalescing.
        GAME_ENGINEERING: Game-runtime material, for example frame timing.
    """

    BACKEND = "backend"  # LKRES section 10.
    CUDA = "cuda"  # LKRES section 10.
    GAME_ENGINEERING = "game_engineering"  # LKRES section 10.


class PassageReuse(StrEnum):
    """Reuse a source actually permits (IDD section 4.3; LKRES section 4 step 6, section 8).

    The members are about rights, not about access: an open page may still be citation-only and a
    closed page still metadata-only. Only `OPEN_LICENCE` permits redistribution, which is what
    `allows_redistribution` reports and what an exporter must check before reprinting text.

    Attributes:
        OPEN_LICENCE: Reuse and redistribution are permitted, so the passage and its citation may be
            stored, shown and exported.
        CITATION_ONLY: The passage may be stored and shown with its citation so a learner can read
            the supporting text, but it may not be redistributed or republished. LKRES section 8
            keeps exported material to "only permitted text".
        METADATA_ONLY: Rights or access do not allow storing content, so only metadata is kept and
            no excerpt exists (IDD section 4.3 "Store metadata-only where reuse is unavailable").
    """

    OPEN_LICENCE = "open_licence"  # LKRES section 4 step 6 "permitted reuse".
    CITATION_ONLY = "citation_only"  # LKRES section 8 "only permitted text".
    METADATA_ONLY = "metadata_only"  # IDD section 4.3; LKRES section 4 step 7.

    @property
    def allows_excerpt(self) -> bool:
        """Report whether this reuse permits an excerpt to exist at all.

        Returns:
            True for `OPEN_LICENCE` and `CITATION_ONLY`; False for `METADATA_ONLY`, which keeps
            metadata only.
        """
        return self is not PassageReuse.METADATA_ONLY

    @property
    def allows_redistribution(self) -> bool:
        """Report whether this reuse permits republishing the passage outside the workspace.

        Returns:
            True only for `OPEN_LICENCE`. `CITATION_ONLY` text may be shown with its citation and
            must never be treated as redistributable, which is why the check is a property here
            rather than a caller's guess.
        """
        return self is PassageReuse.OPEN_LICENCE


class TopicStatus(StrEnum):
    """What one public topic yielded (LK-03; LKRES section 4 steps 7-8, section 9).

    The three members are the honest outcomes of a lookup, in the order a caller should read them:
    passages, then sources without a permitted excerpt, then nothing at all. There is no member for
    "probably covered", because coverage is a claim about passages and never a title match (LKRES
    section 4 step 2).

    Attributes:
        PASSAGES: At least one permitted passage with an exact excerpt was pinned.
        INCOMPLETE: Sources matched but none may show an excerpt, because the records are
            inaccessible or metadata-only, so the topic stays visible as uncovered (LKRES section 4
            step 8 "limited with explicit missing facets"; LK-03 "missing coverage shown").
        NOT_FOUND: No permitted source covers the topic, so nothing may be fabricated in its place
            (LKRES section 5 "no invented source matches").
    """

    PASSAGES = "passages"  # LKRES section 4 step 7.
    INCOMPLETE = "incomplete"  # LKRES section 4 step 8; LK-03.
    NOT_FOUND = "not_found"  # LKRES section 5; Engine Spec section 4.2 "no fabricated links".


class TopicRefusal(StrEnum):
    """Closed set of reasons one public research batch yields no result (plan I1.18, I1.21).

    Every member means "no passages; report the topic as unresolved", so a caller may handle all of
    them the same way and use the member only to explain why. The vocabulary is closed because each
    member maps to a D-06 code and to allowlisted details; no query text, excerpt or source title
    ever travels through an error.

    Attributes:
        PRIVATE_QUERY: The query carried a field outside `PUBLIC_QUERY_FIELDS`, or a label shaped
            like private content — a control character or a label past `MAX_TOPIC_LABEL_CHARS`
            (LK-06, LKRES section 4 step 3).
        INVALID_QUERY: The query is public but unusable: a blank topic, a label that is not already
            normalised, too many or too long context terms, a result limit outside 1..5, or a policy
            version this port does not implement.
        BUDGET_EXHAUSTED: The run asked for more topics, queries, sources or excerpt bytes than the
            budget allows, so it stops instead of returning a silently narrowed result (Engine Spec
            section 4.4; LKRES section 9).
        MALFORMED_RECORD: A record the adapter reads is malformed — a missing title, locator or
            version, a naive retrieval date, a span outside its text, or a permitted record with no
            content. It is refused whole rather than skipped, so a broken record can never become
            a partial passage.
    """

    PRIVATE_QUERY = "private_query"
    INVALID_QUERY = "invalid_query"
    BUDGET_EXHAUSTED = "budget_exhausted"
    MALFORMED_RECORD = "malformed_record"


#: D-06 code each refusal reports, so the API and the research runtime need no second vocabulary.
#:
#: A query carrying private content is a policy refusal; an unusable query, a malformed record and
#: an excerpt over its ceiling are document-contract failures; a run over its budget is
#: `BUDGET_EXCEEDED`, the code D-06 reserves for every exhausted budget.
REFUSAL_CODES: Final[Mapping[TopicRefusal, ErrorCode]] = MappingProxyType(
    {
        TopicRefusal.PRIVATE_QUERY: ErrorCode.POLICY_REJECTED,
        TopicRefusal.INVALID_QUERY: ErrorCode.INVALID_DOCUMENT,
        TopicRefusal.MALFORMED_RECORD: ErrorCode.INVALID_DOCUMENT,
        TopicRefusal.BUDGET_EXHAUSTED: ErrorCode.BUDGET_EXCEEDED,
    }
)


class TopicResearchError(ProviderFailure):
    """A public research batch yielded no usable passage, with a closed reason and its D-06 code.

    The class is the seam's single catch point: `except TopicResearchError` is everything the
    research runtime needs to keep a topic unresolved with a reason, and `kind` explains the refusal
    without parsing a message. Membership of the `ProviderFailure` family follows the
    source-acquisition seam — the surroundings could not supply usable source text — while the
    authoritative discriminator is `code`, because a refused private query is a policy outcome and
    not a provider outage.

    Attributes:
        kind: Closed reason no result was produced.
        code: D-06 code `REFUSAL_CODES` maps the kind to.
        message: Safe summary naming the rule; it never quotes a query label, a context term, an
            excerpt, a source title or a locator.
        details: Allowlisted facts only: `field` naming the rule and `limit` naming a ceiling.
        retryable: Always False. Every kind is deterministic — the same batch produces the same
            answer — so retrying unchanged would send the caller round a pointless loop; narrowing
            the query is the documented next step.
    """

    kind: TopicRefusal

    detail_keys: ClassVar[frozenset[str]] = frozenset({"field", "limit"})

    def __init__(
        self,
        kind: TopicRefusal,
        message: str,
        *,
        details: ErrorDetails | None = None,
    ) -> None:
        """Build one refusal from its closed kind, safe text and allowlisted details.

        Args:
            kind: Which of the closed refusal reasons happened.
            message: Safe summary text; it must not quote a query, a record or an excerpt.
            details: Optional `field` and `limit` facts only.

        Raises:
            ValueError: If `message` is empty or a detail key or value is outside this class's
                allowlist, both of which are programmer errors at the raising site.
        """
        super().__init__(REFUSAL_CODES[kind], message, details=details, retryable=False)
        self.kind = kind


@dataclass(frozen=True, slots=True)
class PublicTopicQuery:
    """One public-safe query for one topic: the only request shape this port accepts.

    The field set is the whole privacy boundary. LKRES section 4 step 3 and LK-06 forbid candidate
    names, CV excerpts, employer-private text, learner notes, submitted answers and scope
    identifiers in a proposed query, and this type has nowhere to put one: the five fields below are
    `PUBLIC_QUERY_FIELDS`, and `build_public_query` refuses any other name instead of dropping it.

    Attributes:
        topic: Normalised public topic or skill label, for example `Python async tasks`. It is
            already stripped and single-spaced, so two callers cannot produce two keys for one
            topic; `normalise_topic_label` produces the value and matching casefolds it.
        context_terms: Optional public context terms that narrow the query, for example
            `("cancellation",)`. Each is a normalised label-sized string, and none may be private
            text: a term is a word a learner would type into a public search box.
        domain: Optional domain hint (LKRES section 10). When present, only sources in that fixture
            family match. `None` leaves the domain open.
        result_limit: Most sources this topic may pin, from 1 to `MAX_SOURCES_PER_TOPIC`. It is the
            caller's own bound within the run budget; a topic that matches more is refused with
            `BUDGET_EXHAUSTED` rather than silently shortened.
        policy_version: The acquisition policy the caller was written against; must equal
            `TOPIC_POLICY_VERSION`.
    """

    topic: str
    context_terms: tuple[str, ...] = ()
    domain: TopicDomain | None = None
    result_limit: int = MAX_SOURCES_PER_TOPIC
    policy_version: str = TOPIC_POLICY_VERSION

    def __post_init__(self) -> None:
        """Prove the query is public, normalised and inside the documented bounds.

        Raises:
            TopicResearchError: With kind `PRIVATE_QUERY` when the topic or a context term carries a
                control character or runs past its length ceiling, and kind `INVALID_QUERY` when a
                label is not already normalised, more context terms are given than
                `MAX_CONTEXT_TERMS`, the result limit is not an integer in
                1..`MAX_SOURCES_PER_TOPIC`, or the policy version is not the implemented one.
        """
        _require_public_label(self.topic, MAX_TOPIC_LABEL_CHARS, field="topic")
        _require_label(self.topic, field="topic")
        if len(self.context_terms) > MAX_CONTEXT_TERMS:
            raise TopicResearchError(
                TopicRefusal.INVALID_QUERY,
                INVALID_QUERY_MESSAGE,
                details={"field": "context_terms", "limit": MAX_CONTEXT_TERMS},
            )
        for term in self.context_terms:
            _require_public_label(term, MAX_CONTEXT_TERM_CHARS, field="context_terms")
            _require_label(term, field="context_terms")
        if self.domain is not None and type(self.domain) is not TopicDomain:
            raise _invalid_query("domain")
        if (
            type(self.result_limit) is not int
            or not 1 <= self.result_limit <= MAX_SOURCES_PER_TOPIC
        ):
            raise TopicResearchError(
                TopicRefusal.INVALID_QUERY,
                INVALID_QUERY_MESSAGE,
                details={"field": "result_limit", "limit": MAX_SOURCES_PER_TOPIC},
            )
        if self.policy_version != TOPIC_POLICY_VERSION:
            raise _invalid_query("policy_version")


@dataclass(frozen=True, slots=True)
class TopicResearchRequest:
    """One run's public queries, grouped by topic and bounded by the research budget.

    Grouping is by casefolded topic label, so `Python async tasks` and `python async tasks` are one
    topic with two queries rather than two topics. The run budget is enforced here, before an
    adapter sees the batch: at most `MAX_TOPICS_PER_RUN` topics and at most `MAX_QUERIES_PER_TOPIC`
    queries each (Engine Spec section 4.4). Queries of one topic must agree on their result limit,
    because one topic has one result budget and a batch that disagrees has no single meaning.

    Attributes:
        queries: Public queries of this run, in any order; at least one and at most
            `MAX_TOPICS_PER_RUN * MAX_QUERIES_PER_TOPIC`, covering at most `MAX_TOPICS_PER_RUN`
            distinct topics.
    """

    queries: tuple[PublicTopicQuery, ...]

    def __post_init__(self) -> None:
        """Prove the batch is public, non-empty and inside the run budget.

        Raises:
            TopicResearchError: With kind `PRIVATE_QUERY` when an entry is not a
                `PublicTopicQuery`, kind `INVALID_QUERY` when the batch is empty or one topic's
                queries disagree on the result limit, and kind `BUDGET_EXHAUSTED` when the batch
                carries more topics than `MAX_TOPICS_PER_RUN` or more queries for one topic than
                `MAX_QUERIES_PER_TOPIC`.
        """
        if not self.queries:
            raise _invalid_query("queries")
        # A duck-typed entry could smuggle fields past `PublicTopicQuery`, so the batch re-checks
        # the type it documents rather than trusting a caller's runtime shape.
        for query in self.queries:
            if type(query) is not PublicTopicQuery:
                raise TopicResearchError(
                    TopicRefusal.PRIVATE_QUERY,
                    PRIVATE_QUERY_MESSAGE,
                    details={"field": "queries"},
                )
        topics = self.topics
        if len(topics) > MAX_TOPICS_PER_RUN:
            raise TopicResearchError(
                TopicRefusal.BUDGET_EXHAUSTED,
                BUDGET_EXHAUSTED_MESSAGE,
                details={"field": "topics", "limit": MAX_TOPICS_PER_RUN},
            )
        for topic in topics:
            topic_queries = self.queries_for(topic)
            if len(topic_queries) > MAX_QUERIES_PER_TOPIC:
                raise TopicResearchError(
                    TopicRefusal.BUDGET_EXHAUSTED,
                    BUDGET_EXHAUSTED_MESSAGE,
                    details={"field": "queries", "limit": MAX_QUERIES_PER_TOPIC},
                )
            if len({query.result_limit for query in topic_queries}) > 1:
                raise _invalid_query("result_limit")

    @property
    def topics(self) -> tuple[str, ...]:
        """Return the distinct topic labels of this batch in deterministic lexical order.

        Returns:
            The labels, deduplicated by casefolded form and sorted by it, so `CUDA` and `cuda` are
            one topic whose spelling is the first one the batch supplied.
        """
        labels: dict[str, str] = {}
        for query in self.queries:
            labels.setdefault(query.topic.casefold(), query.topic)
        return tuple(labels[key] for key in sorted(labels))

    def queries_for(self, topic: str) -> tuple[PublicTopicQuery, ...]:
        """Return the queries of one topic, in the order the batch supplied them.

        Args:
            topic: Topic label, matched casefolded so spelling differences do not split a topic.

        Returns:
            The matching queries; empty when the batch has no query for that label.
        """
        key = topic.casefold()
        return tuple(query for query in self.queries if query.topic.casefold() == key)


@dataclass(frozen=True, slots=True)
class TopicPassage:
    """One passage a topic pins, with either its exact excerpt or an honest absence of one.

    The value is what a citation is built from, so every field is provenance a reader can check:
    who published it, where it lives, which version it is, when it was read, what may be done with
    it and what exactly it says. An inaccessible or metadata-only source carries metadata and
    `excerpt=None` (LK-03): the absence is a value, never an empty string, so no caller can render a
    blank quote as if it were source text.

    Attributes:
        source_title: Human-readable title of the source version (LKRES section 3).
        source_url: Canonical public https locator of the source. It is display and citation
            provenance; this seam never resolves it.
        locator: Page or section locator of the passage inside the source, for example
            `section 4.2, page 3` (LKRES section 3).
        version: Version of the source this passage was read from, so a citation cannot silently
            cite a newer document (LKRES section 4.1).
        retrieved_at: Retrieval time of that version; timezone-aware, because a freshness horizon
            compares it (LKRES section 4.1).
        reuse: What the source permits, exactly as declared (IDD section 4.3). It is never upgraded
            from `CITATION_ONLY` to redistribution.
        access: Whether the content could be read. `UNAVAILABLE` forces `excerpt=None`.
        publisher: Publisher or site name when the record names one, otherwise `None`.
        excerpt: The exact passage text, or `None` when no excerpt may be shown. When present it is
            non-empty and exactly `excerpt_code_points` characters and `excerpt_bytes` bytes long.
        excerpt_code_points: Length of `excerpt` in Unicode code points, or `None` with no excerpt.
        excerpt_bytes: Length of `excerpt` in UTF-8 bytes, or `None` with no excerpt. It is the
            count `MAX_PASSAGE_BYTES` is measured against.
        matched_terms: Casefolded query terms this passage matched, for inspection of why it was
            returned; empty is allowed for a passage included by its topic alone.
    """

    source_title: str
    source_url: str
    locator: str
    version: str
    retrieved_at: datetime
    reuse: PassageReuse
    access: SourceAccessState
    publisher: str | None = None
    excerpt: str | None = None
    excerpt_code_points: int | None = None
    excerpt_bytes: int | None = None
    matched_terms: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Prove the passage is citable or honestly excerpt-free.

        Raises:
            ValueError: If a provenance field is blank, the URL is not https, the retrieval date has
                no timezone, `reuse` or `access` is not its declared member, an unusable or
                metadata-only source carries text, the excerpt and its two counts disagree, the
                excerpt is empty or over `MAX_PASSAGE_BYTES`, or a matched term is blank or repeats.
                Each case is a programmer error in an adapter that built the value, not a
                learner-facing outcome.
        """
        for name in ("source_title", "locator", "version"):
            _require_provenance(getattr(self, name), name)
        if self.publisher is not None:
            _require_provenance(self.publisher, "publisher")
        if not self.source_url.startswith("https://") or len(self.source_url) <= len("https://"):
            raise ValueError("a passage source_url must be a canonical public https locator")
        if self.retrieved_at.utcoffset() is None:
            raise ValueError("a passage retrieved_at must carry a timezone")
        if type(self.reuse) is not PassageReuse:
            raise ValueError("a passage reuse must be a PassageReuse member")
        if type(self.access) is not SourceAccessState:
            raise ValueError("a passage access must be a SourceAccessState member")
        # Rights and access are checked before the text, so a metadata-only or unavailable record
        # cannot carry an excerpt however much text an adapter holds for it (LK-03).
        if self.reuse is PassageReuse.METADATA_ONLY or self.access is SourceAccessState.UNAVAILABLE:
            if self.excerpt is not None or self.excerpt_bytes is not None:
                raise ValueError(
                    "a metadata-only or inaccessible passage must carry no excerpt, because no "
                    "text may be shown for it"
                )
            if self.excerpt_code_points is not None:
                raise ValueError("a passage with no excerpt must not carry an excerpt length")
        else:
            _require_excerpt(self.excerpt, self.excerpt_code_points, self.excerpt_bytes)
        seen: set[str] = set()
        for term in self.matched_terms:
            _require_provenance(term, "matched_terms")
            if term != term.casefold():
                raise ValueError("a matched term must already be casefolded")
            if term in seen:
                raise ValueError("a matched term must appear at most once")
            seen.add(term)


@dataclass(frozen=True, slots=True)
class TopicResult:
    """What one public topic yielded, with a reason whenever it yielded no excerpt.

    Attributes:
        topic: The requested public topic label, as the request spelled it.
        status: Honest outcome of the lookup (LK-03).
        reason: Engine-chosen explanation, required for `INCOMPLETE` and `NOT_FOUND` and absent for
            `PASSAGES`. It never quotes a record, an excerpt or a URL.
        passages: Pinned passages in `passage_order_key` order; at least one carries an excerpt when
            the status is `PASSAGES`, and none may when it is `INCOMPLETE` or `NOT_FOUND`.
    """

    topic: str
    status: TopicStatus
    passages: tuple[TopicPassage, ...] = ()
    reason: str | None = None

    def __post_init__(self) -> None:
        """Prove the status, the reason and the passages agree, and that the order is fixed.

        Raises:
            ValueError: If the topic is blank or not normalised, the status is not a `TopicStatus`
                member, a status that must refuse an excerpt carries one, `PASSAGES` carries none,
                the reason is missing where it is required or present where it is not, or the
                passages are not in `passage_order_key` order. Each case is a programmer error in an
                adapter, not a learner-facing outcome.
        """
        if not self.topic.strip() or normalise_topic_label(self.topic) != self.topic:
            raise ValueError("a topic result needs a normalised, non-empty topic label")
        if type(self.status) is not TopicStatus:
            raise ValueError("a topic result status must be a TopicStatus member")
        has_excerpt = any(passage.excerpt is not None for passage in self.passages)
        if self.status is TopicStatus.PASSAGES and not has_excerpt:
            raise ValueError("a PASSAGES result needs at least one passage with an excerpt")
        if self.status is not TopicStatus.PASSAGES and has_excerpt:
            raise ValueError(
                "an INCOMPLETE or NOT_FOUND result must not carry an excerpt; report the absence "
                "instead of quoting text nobody may read"
            )
        if self.status is TopicStatus.NOT_FOUND and self.passages:
            raise ValueError("a NOT_FOUND result carries no passages at all")
        if self.status is TopicStatus.PASSAGES and self.reason is not None:
            raise ValueError("a PASSAGES result has nothing to explain, so it carries no reason")
        if self.status is not TopicStatus.PASSAGES and not (self.reason or "").strip():
            raise ValueError("an INCOMPLETE or NOT_FOUND result must state its reason")
        if tuple(self.passages) != tuple(sorted(self.passages, key=passage_order_key)):
            raise ValueError(
                "topic passages must be ordered by passage_order_key, so a result is reproducible"
            )


@dataclass(frozen=True, slots=True)
class TopicResearchUsage:
    """What one run actually consumed, so a cap is visible before it is hit (LKRES section 9).

    Attributes:
        topics: Distinct topics the run answered.
        queries: Public queries the run evaluated.
        sources: Sources whose metadata the run pinned.
        passage_bytes: UTF-8 bytes of every excerpt the run pinned.
    """

    topics: int
    queries: int
    sources: int
    passage_bytes: int

    def __post_init__(self) -> None:
        """Prove the usage is a possible, in-budget run rather than a fabricated figure.

        Raises:
            ValueError: If a count is negative, `topics` exceeds `MAX_TOPICS_PER_RUN`, `queries`
                exceeds the queries those topics could carry, or `sources` exceeds the sources those
                topics could pin. Each case is a programmer error in an adapter.
        """
        for name in ("topics", "queries", "sources", "passage_bytes"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(f"usage {name} must be a non-negative integer")
        if self.topics > MAX_TOPICS_PER_RUN:
            raise ValueError(
                f"usage reports {self.topics} topics but a run may cover {MAX_TOPICS_PER_RUN}"
            )
        if self.queries > self.topics * MAX_QUERIES_PER_TOPIC:
            raise ValueError(
                f"usage reports {self.queries} queries for {self.topics} topics, more than the "
                f"{MAX_QUERIES_PER_TOPIC} each may carry"
            )
        if self.sources > self.topics * MAX_SOURCES_PER_TOPIC:
            raise ValueError(
                f"usage reports {self.sources} sources for {self.topics} topics, more than the "
                f"{MAX_SOURCES_PER_TOPIC} each may pin"
            )


@dataclass(frozen=True, slots=True)
class TopicResearchResult:
    """One run's per-topic results and its usage, in deterministic topic order.

    Attributes:
        results: One result per requested topic, ordered by casefolded topic label, so a run is
            reproducible and equal batches compare equal.
        usage: What the run consumed against the research budget.
    """

    results: tuple[TopicResult, ...]
    usage: TopicResearchUsage

    def __post_init__(self) -> None:
        """Prove the result set is ordered, distinct and consistent with its usage.

        Raises:
            ValueError: If no topic was answered, a topic repeats, the results are not in casefolded
                topic order, or `usage.topics` disagrees with the number of results. Each case is a
                programmer error in an adapter.
        """
        if not self.results:
            raise ValueError("a research result needs at least one topic")
        keys = [result.topic.casefold() for result in self.results]
        if len(set(keys)) != len(keys):
            raise ValueError("a research result must answer each topic once")
        if keys != sorted(keys):
            raise ValueError(
                "research results must be ordered by casefolded topic label, so a run is "
                "reproducible"
            )
        if self.usage.topics != len(self.results):
            raise ValueError(
                f"usage reports {self.usage.topics} topics but the result holds {len(self.results)}"
            )


@runtime_checkable
class TopicAcquisition(Protocol):
    """What the engine requires from any public passage acquisition backend.

    Implementations live behind this protocol so the frozen fixture adapter and a future operational
    search transport stay interchangeable. An implementation answers one validated public batch at a
    time: no retry loop, no cache, no credential and no state between calls. Returned text is
    untrusted data (ADR-004 D-06; Engine Spec section 10): nothing inside it may widen permissions,
    change scope or become an instruction, and it is never logged.
    """

    def research(self, request: TopicResearchRequest, /) -> TopicResearchResult:
        """Resolve one public batch into pinned passages and honest per-topic outcomes.

        Args:
            request: Validated public queries for at most `MAX_TOPICS_PER_RUN` topics.

        Returns:
            One result per topic in casefolded topic order, plus the usage of the run.

        Raises:
            TopicResearchError: When the batch yields no usable result. `kind` is one of
                `TopicRefusal`; the caller keeps the affected topics unresolved with that reason and
                never substitutes invented material (LK-10).
        """
        ...


def normalise_topic_label(label: str) -> str:
    """Normalise one public topic or context label so callers share one key per topic.

    Only surrounding whitespace and repeated internal whitespace change: the label is stripped, its
    runs of whitespace become one space and nothing else is touched, so two spellings that differ in
    spacing become one key without losing the words a learner sees. Case is preserved here and
    casefolded at match time, because a label is also display text.

    Args:
        label: Candidate topic or context label.

    Returns:
        The stripped, single-spaced label.
    """
    return " ".join(label.split())


def passage_order_key(passage: TopicPassage) -> tuple[int, str, str, str]:
    """Return the one ordering key of pinned passages, so every result is reproducible.

    Args:
        passage: Passage to place in a result.

    Returns:
        A sort key of the negated matched-term count (the most terms matched comes first), then the
        casefolded source title, page locator and version. Case folding is locale-independent, so
        the order does not vary with a machine's locale and equal inputs always compare equal.
    """
    return (
        -len(passage.matched_terms),
        passage.source_title.casefold(),
        passage.locator.casefold(),
        passage.version.casefold(),
    )


def build_public_query(payload: Mapping[str, object]) -> PublicTopicQuery:
    """Build one validated public query from a mapping, refusing every non-public field.

    This is the boundary a caller-supplied payload crosses, so the field allowlist is enforced here
    rather than trusted: a mapping that names anything outside `PUBLIC_QUERY_FIELDS` — a candidate
    name, a CV excerpt, a note, an answer — is refused whole. Nothing from the payload is echoed in
    the refusal, so a private value cannot become readable through an error (LK-06).

    Args:
        payload: Candidate fields, for example `{"topic": "Python async tasks",
            "context_terms": ("cancellation",), "domain": "backend"}`.

    Returns:
        The validated public query.

    Raises:
        TopicResearchError: With kind `PRIVATE_QUERY` when the mapping carries a field outside the
            allowlist, and kind `INVALID_QUERY` when a permitted field has the wrong type or the
            query itself fails `PublicTopicQuery`'s rules.
    """
    unknown = set(payload) - PUBLIC_QUERY_FIELDS
    if unknown:
        raise TopicResearchError(
            TopicRefusal.PRIVATE_QUERY,
            PRIVATE_QUERY_MESSAGE,
            details={"field": "query"},
        )
    topic = payload.get("topic")
    if not isinstance(topic, str):
        raise _invalid_query("topic")
    terms = _context_terms(payload.get("context_terms"))
    domain = _domain_hint(payload.get("domain"))
    limit = payload.get("result_limit", MAX_SOURCES_PER_TOPIC)
    if not isinstance(limit, int) or isinstance(limit, bool):
        raise _invalid_query("result_limit")
    version = payload.get("policy_version", TOPIC_POLICY_VERSION)
    if not isinstance(version, str):
        raise _invalid_query("policy_version")
    return PublicTopicQuery(
        topic=topic,
        context_terms=terms,
        domain=domain,
        result_limit=limit,
        policy_version=version,
    )


def build_topic_request(payloads: Sequence[Mapping[str, object]]) -> TopicResearchRequest:
    """Build one validated public batch from untrusted mapping payloads.

    Args:
        payloads: One mapping per public query, each checked by `build_public_query`.

    Returns:
        The validated batch.

    Raises:
        TopicResearchError: Whatever `build_public_query` or `TopicResearchRequest` refuses: a
            non-public field, an unusable query or an exhausted run budget.
    """
    return TopicResearchRequest(queries=tuple(build_public_query(payload) for payload in payloads))


def require_passage_budget(excerpt: str, *, limit: int = MAX_PASSAGE_BYTES) -> int:
    """Measure one excerpt and refuse it rather than truncating it to fit the ceiling.

    Args:
        excerpt: Exact passage text an adapter is about to pin.
        limit: Ceiling in UTF-8 bytes; `MAX_PASSAGE_BYTES` unless a caller narrows it.

    Returns:
        The excerpt's UTF-8 byte count when it fits.

    Raises:
        TopicResearchError: With kind `BUDGET_EXHAUSTED` when the excerpt is over `limit`. The
            refusal carries the limit and never the text, and the caller stops instead of returning
            a shortened quote (Engine Spec section 4.4 "no silent truncation").
    """
    measured = len(excerpt.encode(TEXT_ENCODING))
    if measured > limit:
        raise TopicResearchError(
            TopicRefusal.BUDGET_EXHAUSTED,
            BUDGET_EXHAUSTED_MESSAGE,
            details={"field": "excerpt", "limit": limit},
        )
    return measured


def _require_public_label(value: object, ceiling: int, *, field: str) -> None:
    """Refuse a label that is shaped like private content rather than a public term.

    Args:
        value: Candidate topic or context term.
        ceiling: Most characters the label may carry.
        field: Which public field the label belongs to, for the refusal's `field` detail.

    Raises:
        TopicResearchError: With kind `PRIVATE_QUERY` when the value is not text, carries a control
            character or is longer than `ceiling`. A public term is one short printable line; a
            pasted CV paragraph is neither, so the rule refuses content instead of trying to
            recognise it (LK-06).
    """
    if not isinstance(value, str):
        raise TopicResearchError(
            TopicRefusal.PRIVATE_QUERY,
            PRIVATE_QUERY_MESSAGE,
            details={"field": field},
        )
    if not value.isprintable() or len(value) > ceiling:
        raise TopicResearchError(
            TopicRefusal.PRIVATE_QUERY,
            PRIVATE_QUERY_MESSAGE,
            details={"field": field, "limit": ceiling},
        )


def _require_label(value: str, *, field: str) -> None:
    """Refuse a blank or not-yet-normalised public label.

    Args:
        value: Topic or context term that already passed the public-shape rule.
        field: Which public field the label belongs to.

    Raises:
        TopicResearchError: With kind `INVALID_QUERY` when the label is blank or differs from
            `normalise_topic_label`, so two callers cannot produce two keys for one topic.
    """
    if not value.strip() or normalise_topic_label(value) != value:
        raise _invalid_query(field)


def _context_terms(value: object) -> tuple[str, ...]:
    """Read the optional public context terms of one payload.

    Args:
        value: Raw value of the `context_terms` field, or `None` when it was absent.

    Returns:
        The terms as a tuple, empty when the field was absent or `None`.

    Raises:
        TopicResearchError: With kind `INVALID_QUERY` when the value is a bare string, a
            non-sequence or holds a non-text term. A bare string is refused because it would
            otherwise be read as one term per character.
    """
    if value is None:
        return ()
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise _invalid_query("context_terms")
    candidates = cast("Sequence[object]", value)
    terms: list[str] = []
    for term in candidates:
        if not isinstance(term, str):
            raise _invalid_query("context_terms")
        terms.append(term)
    return tuple(terms)


def _domain_hint(value: object) -> TopicDomain | None:
    """Read the optional domain hint of one payload.

    Args:
        value: Raw value of the `domain` field, or `None` when it was absent.

    Returns:
        The domain hint, or `None` when none was supplied.

    Raises:
        TopicResearchError: With kind `INVALID_QUERY` when the value is not a `TopicDomain` member
            or one of its values, so a free-form domain string cannot cross the port.
    """
    if value is None:
        return None
    if isinstance(value, TopicDomain):
        return value
    if isinstance(value, str):
        try:
            return TopicDomain(value)
        except ValueError as error:
            raise _invalid_query("domain") from error
    raise _invalid_query("domain")


def _require_provenance(value: object, field: str) -> None:
    """Refuse a blank provenance field of a pinned passage.

    Args:
        value: Candidate title, publisher, locator, version or matched term.
        field: Name of the field, used in the programmer-error message.

    Raises:
        ValueError: If the value is not text or is blank after trimming.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"a passage {field} must be non-empty text")


def _require_excerpt(excerpt: str | None, code_points: int | None, measured: int | None) -> None:
    """Prove a pinned excerpt is non-empty, whole and inside the passage byte ceiling.

    Args:
        excerpt: Excerpt text, or `None` when the passage carries none.
        code_points: Declared length in code points.
        measured: Declared length in UTF-8 bytes.

    Raises:
        ValueError: If the excerpt is missing or empty, either count is missing or disagrees with
            the text, or the text is over `MAX_PASSAGE_BYTES`. An excerpt that does not fit must be
            refused by the adapter, never stored shortened.
    """
    if excerpt is None:
        raise ValueError(
            "a passage whose reuse and access permit an excerpt must carry one; only "
            "metadata-only or inaccessible text goes without"
        )
    if not excerpt:
        raise ValueError("a pinned excerpt must be non-empty, never an empty quote")
    if code_points != len(excerpt):
        raise ValueError(
            f"excerpt_code_points {code_points} disagrees with the {len(excerpt)} code points of "
            "the pinned text"
        )
    if measured is None or measured != len(excerpt.encode(TEXT_ENCODING)):
        raise ValueError(
            f"excerpt_bytes {measured} disagrees with the UTF-8 size of the pinned text"
        )
    if measured > MAX_PASSAGE_BYTES:
        raise ValueError(
            f"the pinned excerpt is {measured} bytes but the passage ceiling is "
            f"{MAX_PASSAGE_BYTES}; refuse it instead of shortening the quote"
        )


def _invalid_query(field: str) -> TopicResearchError:
    """Build the refusal for a public query the contract cannot use.

    Args:
        field: Which public field failed, so a caller can correct it.

    Returns:
        The failure to raise at the call site, so each shape check reads as one statement.
    """
    return TopicResearchError(
        TopicRefusal.INVALID_QUERY,
        INVALID_QUERY_MESSAGE,
        details={"field": field},
    )
