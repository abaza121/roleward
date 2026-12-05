"""The provider-neutral public search seam: one query in, normalised, capped search hits out.

LKRES section 4 step 2 and plan section 7.6 give the research runtime one job before extraction:
turn a public-safe query into a bounded list of candidate pages, each with enough provenance to be
evaluated later (provider, the query it answered, the provider's own rank, title, canonical locator,
a discovery snippet and an authority hint). D-23 fixes the provider family — a free composite of
Microsoft Learn, MDN, Wikipedia and Stack Exchange, with Brave optional — and D-24 fixes the budget.
This module is the seam for that work and nothing wider: it owns the request shape, the normalised
result shape, the canonical-locator rule, the result order, the caps and the typed limited outcome.
It owns no transport, no credential, no cache and no provider: those live in
`roleward.adapters.search` behind this protocol.

Public-safe queries only
------------------------
LKRES section 4 step 3 requires queries that "do not include candidate names, CV excerpts,
employer-private materials, private notes or submitted answers", and LK-06 is the acceptance case
for refusing one. `PublicSearchQuery` therefore carries four fields and no others: a normalised
topic label, the query text, the per-query result limit and a policy marker. There is deliberately
no field for a candidate, an employer, a note, an answer or a scope, so a private value cannot cross
the port by being passed and ignored; a mapping form is refused whole by
`build_public_search_query` with `PRIVATE_FIELD` before a query object exists. Two shape rules back
the field set, because a field allowlist alone cannot stop a caller pasting a CV into the query
text: a control character or a line running past `MAX_QUERY_CHARS` is refused as private content,
since a public search phrase is one short printable line and a pasted CV excerpt is not.
`SearchRequest` groups queries by casefolded topic label and refuses a batch over
`MAX_TOPICS_PER_RUN` topics or `MAX_QUERIES_PER_TOPIC` queries for one topic *before* an adapter
sees it, so exceeding a cap is a typed refusal rather than a silently narrowed run.

One normalised result shape
---------------------------
`SearchResult` is the whole vocabulary a provider may contribute, and it has exactly the seven
fields plan section 7.6 names: provider, query, rank, title, canonical URL, snippet and authority
hint. A provider's own response is parsed in the adapter and never travels past this type, so an
extra JSON field cannot reach a run record, a lesson pack or a client. Constructing one proves it is
canonical and safe: the locator must already equal `canonicalise_search_url` of itself, the title
and snippet are single-line printable text inside their ceilings, the rank is the provider's own
1-based position for that query, and `provider` names a real source provider rather than the
composite. A snippet is discovery text and never a quotation: LKRES section 4 step 2 uses search
hits to find pages, and the extractor, not the search response, supplies the text a citation may
quote.

Canonical locators and one result per page
------------------------------------------
D-24 asks for deduplication, and deduplicating two spellings of one page needs one canonical form:
`canonicalise_search_url` upgrades the scheme to https, lowercases the host, drops a leading `www.`,
a default port, the fragment and the tracking parameters (`utm_*`, `fbclid`, `gclid`, `msclkid` and
their documented relatives), sorts the remaining parameters, and removes a trailing slash. Host case
and trailing-slash differences are how the same Wikipedia or Learn page arrives twice from two
providers, and a tracking parameter is how one provider's own link differs from another's.
`dedupe_results` then keeps the most authoritative copy in `result_order_key` order and records one
`SearchDuplicate` per collapsed page, naming the surviving provider and every dropped one, so the
run record can say what was merged instead of hiding it.

Ordering, caps and limited outcomes
-----------------------------------
`result_order_key` is the one ordering rule: primary authority before secondary, then the documented
provider priority, then the provider's own rank, then the locator. It is deterministic and
locale-independent, so an outcome is reproducible and `SearchOutcome` rejects any other order. The
caps are the D-24 numbers — `MAX_TOPICS_PER_RUN` topics, `MAX_QUERIES_PER_TOPIC` queries each and
`MAX_RESULTS_PER_QUERY` results per query — enforced on the request side by `SearchRequest` and on
the result side by `SearchOutcome`, which refuses more than `MAX_RESULTS_PER_QUERY` results and
requires every hit it lost to the cap to be counted in `dropped_results`. Nothing is expanded
silently, and nothing is invented: a rate limit, an exhausted quota, an unexpected status, an
unreadable body, an unexpected content type or a transport failure is a closed `SearchLimitReason`
on the outcome, and the outcome still carries whatever valid hits arrived. A limited outcome is
never an exception, because a pack that lost one provider can still be prepared from the others
(plan section 7.6: "Free-tier 429/quota exhaustion is a `limited` pack, not a paid fallback").

The cache key is a URL hash
---------------------------
D-24 requires "a URL-hash cache", so `url_hash` is the port's one digest: the SHA-256 of a canonical
locator, in lowercase hexadecimal. It is deliberately *not* a digest of the query text — a cache key
may be written to a log or a metric label, and a query is caller-supplied prose that the privacy
rules keep out of such places. An adapter caches the response document of one request URL under this
digest, so a repeat search inside the window re-reads one hash and issues no request; the cache
itself, its window and its bounds are adapter configuration, not part of this contract.

Independence
------------
The port imports only the standard library, `roleward.engine.contracts` and the D-06 error model. It
reads no clock, opens no socket, holds no credential and keeps no state between calls, so the engine
can depend on it while the transport, the provider list and the cache stay replaceable (ADR-001).
The provider key never crosses this seam: no type here has a field for it, and no outcome or error
can carry one.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import ClassVar, Final, Protocol, runtime_checkable
from urllib.parse import parse_qsl, urlencode, urlsplit

from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.notebook import SourceAuthority
from roleward.engine.runtime.errors import ErrorDetails, ValidationFailure

#: Most topics one search run may carry (D-24 "at most 9 queries/run": 3 topics x 3 queries).
MAX_TOPICS_PER_RUN: Final[int] = 3

#: Most queries one topic may carry (D-24 "3 topics x 3 queries").
MAX_QUERIES_PER_TOPIC: Final[int] = 3

#: Most results one query may keep (D-24 "10 results/query").
MAX_RESULTS_PER_QUERY: Final[int] = 10

#: Ceiling for one public topic label, in characters.
MAX_TOPIC_LABEL_CHARS: Final[int] = 80

#: Ceiling for one public query line, in characters.
MAX_QUERY_CHARS: Final[int] = 120

#: Ceiling for one result title, in characters.
MAX_TITLE_CHARS: Final[int] = 256

#: Ceiling for one discovery snippet, in characters.
#:
#: A snippet is discovery text and never a quotation (LKRES section 4 step 2), so trimming it loses
#: nothing a citation needs; keeping it short keeps a run record small and a provider's marketing
#: prose out of the learner's workspace.
MAX_SNIPPET_CHARS: Final[int] = 480

#: The search policy version every query carries.
#:
#: A caller states the policy it was written against, so a later change to the public field set or
#: to the caps cannot reinterpret an existing caller's request silently (LKRES section 9; the source
#: and topic contracts record their policy versions the same way).
SEARCH_POLICY_VERSION: Final[str] = "search-policy:v1"

#: The complete set of fields a public search query may carry (LKRES section 4 step 3; LK-06).
#:
#: It is the allowlist `build_public_search_query` enforces. Adding a field is a policy version
#: event, because a new field is a new way for content to cross the port.
PUBLIC_QUERY_FIELDS: Final[frozenset[str]] = frozenset({"topic", "text", "limit", "policy_version"})

#: Query-parameter prefixes a canonical locator strips: campaign and analytics tracking (D-24).
TRACKING_PARAM_PREFIXES: Final[tuple[str, ...]] = ("utm_", "pk_", "mtm_", "hsa_")

#: Whole query parameters that only track where a visit came from.
TRACKING_PARAMS: Final[frozenset[str]] = frozenset(
    {
        "fbclid",
        "gclid",
        "dclid",
        "msclkid",
        "yclid",
        "mc_cid",
        "mc_eid",
        "igshid",
        "ref_src",
        "ref_url",
        "srsltid",
        "spm",
    }
)

#: Ports a canonical locator drops because https implies one of them.
DEFAULT_PORTS: Final[frozenset[int]] = frozenset({80, 443})

#: Safe text a query carrying a field outside `PUBLIC_QUERY_FIELDS` carries.
#:
#: It names the rule and never echoes the offending key or value: both are caller-supplied text, and
#: a private field's value must not become reachable through an error (LK-06, D-06).
PRIVATE_FIELD_MESSAGE: Final[str] = (
    "a public search query may carry only the approved public fields: a topic label, query text, a "
    "result limit and a policy version, so it is refused before it can reach a provider"
)

#: Safe text a query whose public fields are shaped wrongly carries.
INVALID_QUERY_MESSAGE: Final[str] = (
    "the public search query is not usable as submitted; its labels must already be normalised and "
    "its limit and policy version must be inside the documented bounds"
)

#: Safe text a request that asked for more than the search budget carries.
BUDGET_EXHAUSTED_MESSAGE: Final[str] = (
    "the request asks for more topics, queries or results per query than the search budget allows; "
    "nothing was returned, so narrow the request instead of reading a narrowed answer"
)


class SearchProviderName(StrEnum):
    """Which source a search hit came from, and which family a search call uses (D-23; plan 7.6).

    The members are the allowlisted providers plan section 7.6 names, plus the composite that fans
    out over the free ones. `free` never appears on a result: it names the seam implementation and
    the family a configuration selects, and `SOURCE_PROVIDERS` is the subset a hit may carry, so a
    run record always says which concrete provider found a page.

    Attributes:
        MICROSOFT_LEARN: Microsoft Learn product documentation (primary authority).
        MDN: MDN Web Docs (primary authority).
        WIKIPEDIA: The Wikipedia API (secondary authority).
        STACK_EXCHANGE: The Stack Exchange API, Stack Overflow first (secondary authority).
        BRAVE: Brave Web Search, optional and keyed (secondary until evaluated).
        FREE_COMPOSITE: The keyless composite of the four free providers; never a hit's provider,
            so no result may name it.
    """

    MICROSOFT_LEARN = "microsoft_learn"
    MDN = "mdn"
    WIKIPEDIA = "wikipedia"
    STACK_EXCHANGE = "stack_exchange"
    BRAVE = "brave"
    FREE_COMPOSITE = "free"


#: Providers a search hit may name, in the order the free composite queries them.
#:
#: Official documentation comes first because LKRES section 4 step 6 and D-24 make it primary;
#: Wikipedia and Stack Exchange supplement it. The composite uses this order as its priority and
#: `SearchResult` uses the subset check to refuse a hit that claims to come from the composite.
FREE_PROVIDER_ORDER: Final[tuple[SearchProviderName, ...]] = (
    SearchProviderName.MICROSOFT_LEARN,
    SearchProviderName.MDN,
    SearchProviderName.WIKIPEDIA,
    SearchProviderName.STACK_EXCHANGE,
)

#: Every provider a search hit may name, in the order a tie is decided.
#:
#: It is the free family plus Brave last, because an optional broad-web index supplements the free
#: documentation family and never outranks it. One ordering table serves the composite's fan-out,
#: the `SearchResult` check that refuses a hit claiming to come from the composite, and the
#: tie-break in `result_order_key`, so the priority a page keeps is one rule rather than three that
#: can disagree.
PROVIDER_PRIORITY: Final[tuple[SearchProviderName, ...]] = (
    *FREE_PROVIDER_ORDER,
    SearchProviderName.BRAVE,
)

#: Every provider a search hit may name.
SOURCE_PROVIDERS: Final[tuple[SearchProviderName, ...]] = PROVIDER_PRIORITY


class SearchLimitReason(StrEnum):
    """Why a search outcome carries fewer hits than the query asked for (D-24; plan 7.6).

    Every member means "the provider answered nothing usable, and nothing is invented in its place".
    The vocabulary is closed because each member decides whether a pack becomes `limited`, and
    because plan section 7.6 forbids a paid fallback: a free-tier refusal is reported, not routed
    around.

    Attributes:
        RATE_LIMITED: The provider refused the call as too frequent, typically HTTP 429 or a
            throttle message (D-24 "free-tier 429").
        QUOTA_EXHAUSTED: The provider's free allowance is used up or the account is refused,
            typically HTTP 402/403 or a quota message.
        UNEXPECTED_STATUS: The provider answered with a status no rule here maps, for example a 404
            for a moved endpoint or a 401 for a refused credential.
        MALFORMED_RESPONSE: The body, or one record inside it, could not be read as a result the
            provider's own documented shape describes.
        UNSUPPORTED_CONTENT_TYPE: The provider answered with a type other than JSON, for example an
            HTML error page from an intermediary.
        TRANSPORT_FAILED: The request failed below HTTP: a timeout, a refused connection or a
            protocol error.
    """

    RATE_LIMITED = "rate_limited"
    QUOTA_EXHAUSTED = "quota_exhausted"
    UNEXPECTED_STATUS = "unexpected_status"
    MALFORMED_RESPONSE = "malformed_response"
    UNSUPPORTED_CONTENT_TYPE = "unsupported_content_type"
    TRANSPORT_FAILED = "transport_failed"


class SearchRefusal(StrEnum):
    """Closed set of reasons a public search request is refused before any provider is called.

    Attributes:
        PRIVATE_FIELD: The request carried a field outside `PUBLIC_QUERY_FIELDS`, or text shaped as
            private content: a control character or a line past its ceiling (LK-06).
        INVALID_QUERY: The request is public but unusable: a blank or not-yet-normalised label, a
            batch with no query, a result limit outside 1..`MAX_RESULTS_PER_QUERY`, or a policy
            version this port does not implement.
        BUDGET_EXHAUSTED: The batch asks for more topics than `MAX_TOPICS_PER_RUN` or more queries
            for one topic than `MAX_QUERIES_PER_TOPIC`, so it stops instead of returning a silently
            narrowed result (D-24).
    """

    PRIVATE_FIELD = "private_field"
    INVALID_QUERY = "invalid_query"
    BUDGET_EXHAUSTED = "budget_exhausted"


#: D-06 code each refusal reports, so a caller needs no second vocabulary.
#:
#: Private content is a policy refusal; an unusable query is a document-contract failure; a batch
#: over its budget is `BUDGET_EXCEEDED`, the code D-06 reserves for every exhausted budget.
REFUSAL_CODES: Final[Mapping[SearchRefusal, ErrorCode]] = MappingProxyType(
    {
        SearchRefusal.PRIVATE_FIELD: ErrorCode.POLICY_REJECTED,
        SearchRefusal.INVALID_QUERY: ErrorCode.INVALID_DOCUMENT,
        SearchRefusal.BUDGET_EXHAUSTED: ErrorCode.BUDGET_EXCEEDED,
    }
)


class SearchRequestError(ValidationFailure):
    """A public search request was refused, with a closed reason and its D-06 code.

    The class is the seam's single catch point for a refused request: `kind` explains the refusal
    without parsing a message, and `code` is the one value the API maps to a status.

    Attributes:
        kind: Closed reason no query was issued.
        code: D-06 code `REFUSAL_CODES` maps the kind to.
        message: Safe summary naming the rule; it never quotes a label, a query or a payload value.
        details: Allowlisted facts only: `field` naming the rule and `limit` naming a ceiling.
        retryable: Always False, because the same request produces the same refusal; narrowing it
            is the documented next step.
    """

    kind: SearchRefusal

    detail_keys: ClassVar[frozenset[str]] = frozenset({"field", "limit"})

    def __init__(
        self,
        kind: SearchRefusal,
        message: str,
        *,
        details: ErrorDetails | None = None,
    ) -> None:
        """Build one refusal from its closed kind, safe text and allowlisted details.

        Args:
            kind: Which of the closed refusal reasons happened.
            message: Safe summary text; it must not quote a query, a label or a payload value.
            details: Optional `field` and `limit` facts only.

        Raises:
            ValueError: If `message` is empty or a detail key or value is outside this class's
                allowlist, both of which are programmer errors at the raising site.
        """
        super().__init__(REFUSAL_CODES[kind], message, details=details, retryable=False)
        self.kind = kind


@dataclass(frozen=True, slots=True)
class PublicSearchQuery:
    """One public-safe search query: the only request shape this port accepts.

    The field set is the whole privacy boundary. LKRES section 4 step 3 and LK-06 forbid candidate
    names, CV excerpts, employer-private text, learner notes and submitted answers in a proposed
    query, and this type has nowhere to put one: the four fields below are the public allowlist, and
    a keyword outside them is a `TypeError` from the constructor rather than a silently dropped
    value.

    Attributes:
        topic: Normalised public topic or skill label the query serves, for example `Python async
            tasks`. Case is preserved for display and casefolded when the request groups topics.
        text: The query text a learner would type into a public search box, already stripped and
            single-spaced so two callers cannot produce two spellings of one query.
        limit: Most results this query may keep, from 1 to `MAX_RESULTS_PER_QUERY`. It is the
            caller's own bound inside the run budget; a provider that offers more is truncated and
            the truncation is counted, never silently accepted.
        policy_version: The search policy the caller was written against; must equal
            `SEARCH_POLICY_VERSION`.
    """

    topic: str
    text: str
    limit: int = MAX_RESULTS_PER_QUERY
    policy_version: str = SEARCH_POLICY_VERSION

    def __post_init__(self) -> None:
        """Prove the query is public, normalised and inside the documented bounds.

        Raises:
            SearchRequestError: With kind `PRIVATE_FIELD` when the topic or text carries a control
                character or runs past its ceiling, and kind `INVALID_QUERY` when a label is not
                already normalised, the limit is not an integer in 1..`MAX_RESULTS_PER_QUERY`, or
                the policy version is not the implemented one.
        """
        _require_public_text(self.topic, MAX_TOPIC_LABEL_CHARS, field="topic")
        _require_public_text(self.text, MAX_QUERY_CHARS, field="text")
        _require_label(self.topic, field="topic")
        _require_label(self.text, field="text")
        if type(self.limit) is not int or not 1 <= self.limit <= MAX_RESULTS_PER_QUERY:
            raise SearchRequestError(
                SearchRefusal.INVALID_QUERY,
                INVALID_QUERY_MESSAGE,
                details={"field": "limit", "limit": MAX_RESULTS_PER_QUERY},
            )
        if self.policy_version != SEARCH_POLICY_VERSION:
            raise _invalid_query("policy_version")


@dataclass(frozen=True, slots=True)
class SearchRequest:
    """One run's public queries, bounded by the D-24 caps and grouped by topic.

    Grouping is by casefolded topic label, so `Python async tasks` and `python async tasks` are one
    topic with two queries rather than two topics. The caps are enforced here, before an adapter
    sees the batch: at most `MAX_TOPICS_PER_RUN` topics and at most `MAX_QUERIES_PER_TOPIC` queries
    each, which is the "3 topics x 3 queries" half of D-24's request budget. A caller that needs
    more must narrow the run rather than receive a quiet subset.

    Attributes:
        queries: Public queries of this request, in any order; at least one and at most
            `MAX_TOPICS_PER_RUN * MAX_QUERIES_PER_TOPIC`, covering at most `MAX_TOPICS_PER_RUN`
            distinct topics.
    """

    queries: tuple[PublicSearchQuery, ...]

    def __post_init__(self) -> None:
        """Prove the batch is public, non-empty and inside the request budget.

        Raises:
            SearchRequestError: With kind `PRIVATE_FIELD` when an entry is not a
                `PublicSearchQuery`, kind `INVALID_QUERY` when the batch is empty, and kind
                `BUDGET_EXHAUSTED` when it carries more topics than `MAX_TOPICS_PER_RUN` or more
                queries for one topic than `MAX_QUERIES_PER_TOPIC`.
        """
        if not self.queries:
            raise _invalid_query("queries")
        # A duck-typed entry could smuggle fields past `PublicSearchQuery`, so the batch re-checks
        # the type it documents rather than trusting a caller's runtime shape.
        for query in self.queries:
            if type(query) is not PublicSearchQuery:
                raise SearchRequestError(
                    SearchRefusal.PRIVATE_FIELD,
                    PRIVATE_FIELD_MESSAGE,
                    details={"field": "queries"},
                )
        if len(self.topics) > MAX_TOPICS_PER_RUN:
            raise SearchRequestError(
                SearchRefusal.BUDGET_EXHAUSTED,
                BUDGET_EXHAUSTED_MESSAGE,
                details={"field": "topics", "limit": MAX_TOPICS_PER_RUN},
            )
        for topic in self.topics:
            if len(self.queries_for(topic)) > MAX_QUERIES_PER_TOPIC:
                raise SearchRequestError(
                    SearchRefusal.BUDGET_EXHAUSTED,
                    BUDGET_EXHAUSTED_MESSAGE,
                    details={"field": "queries", "limit": MAX_QUERIES_PER_TOPIC},
                )

    @property
    def topics(self) -> tuple[str, ...]:
        """Return the distinct topic labels of this request in deterministic lexical order.

        Returns:
            The labels, deduplicated by casefolded form and sorted by it, so `CUDA` and `cuda` are
            topic whose spelling is the first one the request supplied.
        """
        labels: dict[str, str] = {}
        for query in self.queries:
            labels.setdefault(query.topic.casefold(), query.topic)
        return tuple(labels[key] for key in sorted(labels))

    def queries_for(self, topic: str) -> tuple[PublicSearchQuery, ...]:
        """Return the queries of one topic, in the order the request supplied them.

        Args:
            topic: Topic label, matched casefolded so spelling differences do not split a topic.

        Returns:
            The matching queries; empty when the request has no query for that label.
        """
        key = topic.casefold()
        return tuple(query for query in self.queries if query.topic.casefold() == key)


@dataclass(frozen=True, slots=True)
class SearchResult:
    """One normalised search hit: the only shape a provider may contribute to a run.

    The seven fields are plan section 7.6's list and nothing else, so a provider's own response
    fields — pagination cursors, scores, markup, tracking identifiers — are parsed inside its
    adapter and never travel past this type. A snippet is discovery text: it may point at a page and
    may never be quoted as if it were the page's content (LKRES section 4 step 2).

    Attributes:
        provider: Which allowlisted provider found the page. It is never `FREE_COMPOSITE`, because a
            composite only relays hits from the concrete providers it queried.
        query: The public query text this hit answered, already normalised, so a run record can pair
            every result with the query that produced it.
        rank: The provider's own 1-based position of this hit for that query, from 1 to
            `MAX_RESULTS_PER_QUERY`. Gaps are allowed because a hit dropped as malformed is
            removed before ranking is reported.
        title: Human-readable page title as the provider gave it, stripped to single-line printable
            text no longer than `MAX_TITLE_CHARS`.
        url: Canonical https locator, which must already equal `canonicalise_search_url` of itself.
            It is display and evaluation provenance; this seam never fetches it.
        snippet: Short discovery summary, single-line and no longer than `MAX_SNIPPET_CHARS`, or the
            empty string when the provider published no summary. It is never a citation and never
            treated as source text, and an absent summary is reported as absent rather than filled
            in with text nobody wrote.
        authority: Authority hint for ranking, `PRIMARY` for official documentation and `SECONDARY`
            for everything else (LKRES section 4 step 6). It is a hint, never a correctness claim.
    """

    provider: SearchProviderName
    query: str
    rank: int
    title: str
    url: str
    snippet: str
    authority: SourceAuthority

    def __post_init__(self) -> None:
        """Prove the hit is canonical, printable and safe to show.

        Raises:
            ValueError: If the provider is not a concrete source provider, the query is not a
                normalised public label, the rank is not an integer in 1..`MAX_RESULTS_PER_QUERY`,
                the title is blank or either text field is not single-line printable text, the
                snippet is over its ceiling, the authority is not a `SourceAuthority` member, or the
                locator is not its own canonical form. Each case is a programmer error in an
                adapter that built the value, not a learner-facing outcome.
        """
        if type(self.provider) is not SearchProviderName or self.provider not in SOURCE_PROVIDERS:
            raise ValueError(
                "a search result must name a concrete source provider; the free composite relays "
                "hits and never claims one"
            )
        _require_normalised_query(self.query, "a search result")
        if type(self.rank) is not int or not 1 <= self.rank <= MAX_RESULTS_PER_QUERY:
            raise ValueError(
                f"a search result rank is the provider's 1-based position, from 1 to "
                f"{MAX_RESULTS_PER_QUERY}"
            )
        _require_result_text(self.title, MAX_TITLE_CHARS, field="title")
        _require_result_text(self.snippet, MAX_SNIPPET_CHARS, field="snippet", allow_empty=True)
        if type(self.authority) is not SourceAuthority:
            raise ValueError("a search result authority must be a SourceAuthority member")
        canonical = canonicalise_search_url(self.url)
        if canonical is None or canonical != self.url:
            raise ValueError(
                "a search result url must be its own canonical form; canonicalise the provider's "
                "locator before building the hit"
            )


@dataclass(frozen=True, slots=True)
class SearchLimit:
    """One provider's reason for returning fewer hits than the query asked for.

    Attributes:
        provider: Which provider the reason belongs to; a refusal is never attributed to the whole
            composite, so a run record can name the family that failed.
        reason: Closed reason from `SearchLimitReason`.
    """

    provider: SearchProviderName
    reason: SearchLimitReason

    def __post_init__(self) -> None:
        """Prove the limit names a concrete provider and a closed reason.

        Raises:
            ValueError: If the provider is not a concrete source provider or the reason is not a
                `SearchLimitReason` member, both of which are adapter defects.
        """
        if type(self.provider) is not SearchProviderName or self.provider not in SOURCE_PROVIDERS:
            raise ValueError("a search limit must name a concrete source provider")
        if type(self.reason) is not SearchLimitReason:
            raise ValueError("a search limit reason must be a SearchLimitReason member")


@dataclass(frozen=True, slots=True)
class SearchDuplicate:
    """One page several providers returned, with the survivor named and the rest listed.

    Deduplication that only removed the extra copies would make a run record claim a page came from
    one provider when two found it, and would hide that the other provider answered at all. This
    record keeps both facts.

    Attributes:
        canonical_url: Canonical locator the copies collapsed onto.
        kept: The provider whose hit survived, which is the highest authority in `result_order_key`
            order.
        dropped: The providers whose copy was removed, in `PROVIDER_PRIORITY` order; at least one.
    """

    canonical_url: str
    kept: SearchProviderName
    dropped: tuple[SearchProviderName, ...]

    def __post_init__(self) -> None:
        """Prove the survivor and the dropped copies are distinct and readable.

        Raises:
            ValueError: If the locator is not canonical, either side is not a concrete provider, the
                dropped list is empty, repeats, or contains the survivor, or the dropped list is not
                in provider order. Each case is a programmer error in the dedupe step.
        """
        if canonicalise_search_url(self.canonical_url) != self.canonical_url:
            raise ValueError("a duplicate must name the canonical locator it collapsed onto")
        if type(self.kept) is not SearchProviderName or self.kept not in SOURCE_PROVIDERS:
            raise ValueError("a duplicate must name the concrete provider that was kept")
        if not self.dropped:
            raise ValueError("a duplicate records at least one dropped copy")
        if len(set(self.dropped)) != len(self.dropped):
            raise ValueError("a duplicate lists each dropped provider once")
        if self.kept in self.dropped:
            raise ValueError("a duplicate cannot drop the copy it kept")
        priorities = [provider_priority(provider) for provider in self.dropped]
        if priorities != sorted(priorities):
            raise ValueError("a duplicate must list its dropped providers in provider order")


@dataclass(frozen=True, slots=True)
class SearchOutcome:
    """What one public query yielded, in deterministic order, with every loss accounted for.

    The outcome of a search is not an exception: D-24 and plan section 7.6 require a rate limit or
    exhausted quota to degrade to a limited pack, so a failure becomes a `SearchLimit` beside
    whatever valid hits arrived. Nothing in an outcome is invented — a provider that answered
    nothing contributes no result, only a reason.

    Attributes:
        query: The normalised public query text every result answers.
        results: Surviving hits in `result_order_key` order, at most `MAX_RESULTS_PER_QUERY`, with
            most one per canonical locator.
        limits: One entry per provider failure, each provider/reason pair at most once, so a
            refusal does not look like two.
        duplicates: One entry per page several providers returned, naming the survivor. Its locator
            always appears among `results`.
        dropped_results: How many otherwise usable hits the per-query cap removed, so a truncated
            outcome says so instead of looking complete.
    """

    query: str
    results: tuple[SearchResult, ...]
    limits: tuple[SearchLimit, ...] = ()
    duplicates: tuple[SearchDuplicate, ...] = ()
    dropped_results: int = 0

    def __post_init__(self) -> None:
        """Prove the outcome is ordered, capped, consistent and honest about what it lost.

        Raises:
            ValueError: If the query is not a normalised public label, a result is not a
                `SearchResult`, answers a different query, repeats a locator or arrives out of
                `result_order_key` order; if more than `MAX_RESULTS_PER_QUERY` results survive; if a
                limit or duplicate is malformed, repeated or names a page that is not in `results`;
                or if `dropped_results` is not a non-negative integer. Each case is a programmer
                error in an adapter, not a learner-facing outcome.
        """
        _require_normalised_query(self.query, "a search outcome")
        if len(self.results) > MAX_RESULTS_PER_QUERY:
            raise ValueError(
                f"a search outcome holds {len(self.results)} results but a query may keep "
                f"{MAX_RESULTS_PER_QUERY}"
            )
        for result in self.results:
            if type(result) is not SearchResult:
                raise ValueError("a search outcome may hold only SearchResult values")
            if result.query != self.query:
                raise ValueError("every result must answer the outcome's own query")
        if tuple(self.results) != tuple(sorted(self.results, key=result_order_key)):
            raise ValueError(
                "search results must be ordered by result_order_key, so an outcome is reproducible"
            )
        urls = [result.url for result in self.results]
        if len(set(urls)) != len(urls):
            raise ValueError("a search outcome holds one result per canonical locator")
        seen: set[tuple[SearchProviderName, SearchLimitReason]] = set()
        for limit in self.limits:
            if type(limit) is not SearchLimit:
                raise ValueError("a search outcome may hold only SearchLimit values")
            key = (limit.provider, limit.reason)
            if key in seen:
                raise ValueError("a provider's limit is recorded at most once")
            seen.add(key)
        surviving = {result.url: result.provider for result in self.results}
        duplicate_urls: set[str] = set()
        for duplicate in self.duplicates:
            if type(duplicate) is not SearchDuplicate:
                raise ValueError("a search outcome may hold only SearchDuplicate values")
            if duplicate.canonical_url in duplicate_urls:
                raise ValueError("a page is reported as a duplicate at most once")
            duplicate_urls.add(duplicate.canonical_url)
            survivor = surviving.get(duplicate.canonical_url)
            if survivor is None:
                raise ValueError(
                    "a duplicate names a page that did not survive into the outcome's results"
                )
            if survivor is not duplicate.kept:
                raise ValueError("a duplicate's kept provider must be the survivor's provider")
        if type(self.dropped_results) is not int or self.dropped_results < 0:
            raise ValueError("dropped_results must be a non-negative integer")

    @property
    def is_limited(self) -> bool:
        """Report whether the outcome lost anything a caller should know about.

        Returns:
            True when a provider failed or the per-query cap dropped a hit; False for a complete
            outcome. A limited outcome may still carry usable results.
        """
        return bool(self.limits) or self.dropped_results > 0


@dataclass(frozen=True, slots=True)
class DedupedResults:
    """The result of collapsing copies of one page, with the merge recorded.

    Attributes:
        results: Surviving hits in `result_order_key` order, one per canonical locator.
        duplicates: One `SearchDuplicate` per collapsed page.
    """

    results: tuple[SearchResult, ...]
    duplicates: tuple[SearchDuplicate, ...]


@runtime_checkable
class SearchProvider(Protocol):
    """What the engine requires from any public search backend (D-23; plan section 7.6).

    Implementations live behind this protocol so the free composite, the optional Brave adapter and
    a frozen fixture stay interchangeable. An implementation answers one validated public query at a
    time and returns normalised hits: no invented result, no paid fallback and no credential in an
    outcome. Provider text is untrusted data (ADR-004 D-06; Engine Spec section 10) — a title or
    snippet may never widen permissions, change scope or act as an instruction.
    """

    @property
    def name(self) -> SearchProviderName:
        """Return which provider family this implementation is.

        Returns:
            The provider name a limit is attributed to; `FREE_COMPOSITE` for a composite.
        """
        ...

    def search(self, query: PublicSearchQuery, /) -> SearchOutcome:
        """Answer one public query with normalised, capped hits and every loss accounted for.

        Args:
            query: Validated public query, already inside the per-query result cap.

        Returns:
            One outcome whose results all answer this query and are ordered by `result_order_key`.
            A rate limit, an exhausted quota, an unreadable body or a transport failure appears as a
            `SearchLimit` beside whatever valid hits arrived; it is never raised and never replaced
            by an invented result (D-24).
        """
        ...


def normalise_search_label(text: str) -> str:
    """Normalise one public topic label or query line so callers share one spelling.

    Only surrounding whitespace and repeated internal whitespace change: the text is stripped, its
    runs of whitespace become one space and nothing else is touched, so two spaced spellings become
    one key without losing the words a learner typed. Case is preserved, because this text is also
    display text and a query is a phrase rather than an identifier.

    Args:
        text: Candidate topic label or query text.

    Returns:
        The stripped, single-spaced text.
    """
    return " ".join(text.split())


def canonicalise_search_url(locator: str) -> str | None:
    """Return the one canonical form of a search hit's locator, or `None` when it has none.

    The rule is the dedupe key, so every step is there for a difference two providers really
    produce: the scheme becomes https (every allowlisted provider publishes https, and a page
    reachable over both is one page), the host is lowercased and a leading `www.` removed, a default
    port and the fragment are dropped (neither addresses different content), tracking parameters are
    removed and the rest sorted (their order and presence are campaign bookkeeping, not identity),
    and a trailing slash is removed (it addresses the same resource). Nothing else is touched: the
    path keeps its case and its escapes, because a path is case-sensitive on most providers.

    Args:
        locator: Locator exactly as a provider returned it.

    Returns:
        The canonical https locator, or `None` when the locator is not an absolute http(s) URL, has
        no host, carries credentials or names a port that is not a number in range. A refusal to
        canonicalise is how an adapter drops an unusable hit; it never fabricates a locator for one.
    """
    text = locator.strip()
    if not text:
        return None
    # Shape first: a locator that is not an absolute http(s) URL with a host and no credentials
    # names no public page, so it has no canonical form.
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    if parts.scheme.lower() not in {"http", "https"}:
        return None
    if parts.username is not None or parts.password is not None:
        return None
    host = (parts.hostname or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[len("www.") :]
    if not host:
        return None
    if ":" in host:
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        # A port that is neither a number nor in range addresses nothing, so the locator has no
        # canonical form and the hit that carried it is dropped rather than repaired.
        return None
    netloc = host if port is None or port in DEFAULT_PORTS else f"{host}:{port}"
    # A trailing slash addresses the same resource, so it is removed rather than kept as a variant.
    path = parts.path.rstrip("/")
    pairs = [
        (name, value)
        for name, value in parse_qsl(parts.query, keep_blank_values=True)
        if name.casefold() not in TRACKING_PARAMS
        and not name.casefold().startswith(TRACKING_PARAM_PREFIXES)
    ]
    query = urlencode(sorted(pairs))
    return f"https://{netloc}{path}" + (f"?{query}" if query else "")


def url_hash(locator: str) -> str:
    """Return the cache key of one locator: the SHA-256 of its canonical form.

    D-24 fixes a URL-hash cache, and this digest is what makes it a hash rather than a stored
    locator and never a stored query: `url_hash` hashes the canonical URL only, so a key may be kept
    in a metric label or a log line without exposing the query text that produced it.

    Args:
        locator: Absolute locator of the resource being cached.

    Returns:
        The lowercase hexadecimal SHA-256 digest of the canonical locator's UTF-8 bytes.

    Raises:
        ValueError: If the locator cannot be canonicalised, because a cache key must identify a real
            resource and a caller should not cache under a made-up one.
    """
    canonical = canonicalise_search_url(locator)
    if canonical is None:
        raise ValueError("a cache key needs a canonical http(s) locator to hash")
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def provider_priority(provider: SearchProviderName) -> int:
    """Return the documented priority index of one provider family, lowest first.

    Args:
        provider: Provider a hit or a limit names.

    Returns:
        The index in `PROVIDER_PRIORITY`: Microsoft Learn outranks MDN, both outrank Wikipedia and
        Stack Exchange, and Brave supplements all four.

    Raises:
        ValueError: If the provider is not in `PROVIDER_PRIORITY`, which no validated hit or limit
            can be.
    """
    return PROVIDER_PRIORITY.index(provider)


def result_order_key(result: SearchResult) -> tuple[int, int, int, str]:
    """Return the one ordering key of search hits, so every outcome is reproducible.

    Args:
        result: Hit to place in an outcome.

    Returns:
        A sort key of the authority tier (primary first, matching LKRES section 4 step 6 and D-24
        "official docs are primary"), then the provider's `PROVIDER_PRIORITY` index, then the
        provider's own rank and finally the locator. Every part is locale-independent, so equal
        inputs always compare equal.
    """
    return (
        0 if result.authority is SourceAuthority.PRIMARY else 1,
        provider_priority(result.provider),
        result.rank,
        result.url,
    )


def dedupe_results(results: Sequence[SearchResult]) -> DedupedResults:
    """Collapse copies of one page, keeping the most authoritative copy and naming the rest.

    Args:
        results: Hits in any order, from any number of providers.

    Returns:
        The surviving hits in `result_order_key` order, one per canonical locator, plus one
        `SearchDuplicate` per collapsed page. The survivor of a page is its first copy in that
        order, so official documentation wins over a secondary summary and, within a tier, the
        documented provider priority and the provider's own rank decide.

    Raises:
        ValueError: If an entry is not a `SearchResult`, which is a programmer error at the call
            site rather than a provider outcome.
    """
    kept: list[SearchResult] = []
    owners: dict[str, list[SearchProviderName]] = {}
    for result in sorted(results, key=result_order_key):
        if type(result) is not SearchResult:
            raise ValueError("dedupe reads SearchResult values only")
        if result.url in owners:
            owners[result.url].append(result.provider)
            continue
        owners[result.url] = [result.provider]
        kept.append(result)
    duplicates = tuple(
        SearchDuplicate(
            canonical_url=url,
            kept=providers[0],
            dropped=tuple(sorted(providers[1:], key=provider_priority)),
        )
        for url, providers in owners.items()
        if len(providers) > 1
    )
    ordered = tuple(sorted(duplicates, key=lambda duplicate: duplicate.canonical_url))
    return DedupedResults(results=tuple(kept), duplicates=ordered)


def build_public_search_query(payload: Mapping[str, object]) -> PublicSearchQuery:
    """Build one validated public query from a mapping, refusing every non-public field.

    This is the boundary a caller-supplied payload crosses, so the field allowlist is enforced here
    rather than trusted: a mapping that names anything outside `PUBLIC_QUERY_FIELDS` — a candidate
    name, a CV excerpt, a note, an answer — is refused whole. Nothing from the payload is echoed in
    the refusal, so a private value cannot become readable through an error (LK-06).

    Args:
        payload: Candidate fields, for example `{"topic": "Python async tasks", "text": "python
            asyncio task cancellation"}`.

    Returns:
        The validated public query.

    Raises:
        SearchRequestError: With kind `PRIVATE_FIELD` when the mapping carries a field outside the
            allowlist, and kind `INVALID_QUERY` when a permitted field has the wrong type or the
            query itself fails `PublicSearchQuery`'s rules.
    """
    unknown = set(payload) - PUBLIC_QUERY_FIELDS
    if unknown:
        raise SearchRequestError(
            SearchRefusal.PRIVATE_FIELD,
            PRIVATE_FIELD_MESSAGE,
            details={"field": "query"},
        )
    topic = payload.get("topic")
    text = payload.get("text")
    if not isinstance(topic, str) or not isinstance(text, str):
        raise _invalid_query("topic")
    limit = payload.get("limit", MAX_RESULTS_PER_QUERY)
    if not isinstance(limit, int) or isinstance(limit, bool):
        raise _invalid_query("limit")
    version = payload.get("policy_version", SEARCH_POLICY_VERSION)
    if not isinstance(version, str):
        raise _invalid_query("policy_version")
    return PublicSearchQuery(topic=topic, text=text, limit=limit, policy_version=version)


def build_search_request(payloads: Sequence[Mapping[str, object]]) -> SearchRequest:
    """Build one validated request from untrusted mapping payloads.

    Args:
        payloads: One mapping per public query, each checked by `build_public_search_query`.

    Returns:
        The validated request.

    Raises:
        SearchRequestError: Whatever `build_public_search_query` or `SearchRequest` refuses: a
            non-public field, an unusable query or a request over its topic or query budget.
    """
    return SearchRequest(queries=tuple(build_public_search_query(payload) for payload in payloads))


def _require_normalised_query(value: object, owner: str) -> None:
    """Prove the query carried by a result or an outcome is a normalised public label.

    Args:
        value: Query text the adapter recorded.
        owner: What carries the query, for the failure message.

    Raises:
        ValueError: If the value is not text, is blank, differs from `normalise_search_label`, is
            not printable or runs past `MAX_QUERY_CHARS`. A refusal here is an adapter defect, so it
            is a `ValueError` rather than the request refusal a caller-supplied query earns.
    """
    if (
        not isinstance(value, str)
        or not value.strip()
        or normalise_search_label(value) != value
        or not value.isprintable()
        or len(value) > MAX_QUERY_CHARS
    ):
        raise ValueError(f"{owner} needs the normalised public query it answered")


def _require_public_text(value: object, ceiling: int, *, field: str) -> None:
    """Refuse text shaped like private content rather than a public search phrase.

    Args:
        value: Candidate topic label or query text.
        ceiling: Most characters the value may carry.
        field: Which public field the value belongs to, for the refusal's `field` detail.

    Raises:
        SearchRequestError: With kind `PRIVATE_FIELD` when the value is not text, carries a control
            character or newline, or is longer than `ceiling`. A public phrase is one printable
            line; a pasted CV paragraph is neither, so the rule refuses content instead of trying to
            recognise it (LK-06).
    """
    if not isinstance(value, str):
        raise SearchRequestError(
            SearchRefusal.PRIVATE_FIELD,
            PRIVATE_FIELD_MESSAGE,
            details={"field": field},
        )
    if not value.isprintable() or len(value) > ceiling:
        raise SearchRequestError(
            SearchRefusal.PRIVATE_FIELD,
            PRIVATE_FIELD_MESSAGE,
            details={"field": field, "limit": ceiling},
        )


def _require_label(value: str, *, field: str) -> None:
    """Refuse a blank or not-yet-normalised public label.

    Args:
        value: Topic label or query text that already passed the public-shape rule.
        field: Which public field the value belongs to.

    Raises:
        SearchRequestError: With kind `INVALID_QUERY` when the value is blank or differs from
            `normalise_search_label`, so two callers cannot produce two keys for one topic.
    """
    if not value.strip() or normalise_search_label(value) != value:
        raise _invalid_query(field)


def _require_result_text(
    value: object, ceiling: int, *, field: str, allow_empty: bool = False
) -> None:
    """Refuse a title or snippet that is not one printable line inside its ceiling.

    Args:
        value: Candidate title or snippet from a provider.
        ceiling: Most characters the value may carry.
        field: Name of the field, used in the programmer-error message.
        allow_empty: Whether the empty string is a valid value. A snippet may be absent when the
            provider published no summary; a title may not, because a hit without one cannot be
            shown to a learner.

    Raises:
        ValueError: If the value is not text, is blank where blank is not allowed, carries a control
            character or runs past `ceiling`. An adapter normalises a provider's markup into one
            line before building the hit, so a multi-line title is an adapter defect rather than
            something to trim here.
    """
    if not isinstance(value, str):
        raise ValueError(f"a search result {field} must be text")
    if not allow_empty and not value.strip():
        raise ValueError(f"a search result {field} must be non-empty text")
    if not value.isprintable() or len(value) > ceiling:
        raise ValueError(
            f"a search result {field} must be one printable line of at most {ceiling} characters"
        )


def _invalid_query(field: str) -> SearchRequestError:
    """Build the refusal for a public query the contract cannot use.

    Args:
        field: Which public field failed, so a caller can correct it.

    Returns:
        The failure to raise at the call site, so each shape check reads as one statement.
    """
    return SearchRequestError(
        SearchRefusal.INVALID_QUERY,
        INVALID_QUERY_MESSAGE,
        details={"field": field},
    )
