"""The five allowlisted search adapters: Microsoft Learn, MDN, Wikipedia, Stack Exchange and Brave.

Plan section 7.6 and D-23 fix the family: a free composite that needs no key — Microsoft Learn
search, MDN search, the Wikipedia API and the Stack Exchange API — with Brave Web Search as an
optional fifth provider when a credential is configured. Each adapter here does three things and
nothing else: it builds its provider's documented GET request from one validated public query, it
parses that provider's documented response into `SearchResult` values, and it turns anything it
cannot read into the port's closed `SearchLimitReason` instead of an exception or an invented hit.

What each adapter asks for and how it normalises the answer:

* **Microsoft Learn** — `GET https://learn.microsoft.com/api/search` with `search`, `$top` and
  `locale`. Normalises `results[].title`, `results[].url` (completed against the site origin when
  API answers a relative path) and `results[].description`; authority `PRIMARY`.
* **MDN** — `GET https://developer.mozilla.org/api/v1/search` with `q`, `locale` and `size`.
  Normalises `documents[].title`, `documents[].url` or the site-relative `documents[].mdn_url`, and
  `documents[].summary`; authority `PRIMARY`.
* **Wikipedia** — `GET https://en.wikipedia.org/w/api.php` with `action=query`, `list=search`,
  `srsearch`, `srlimit`, `format=json` and `formatversion=2`. Normalises `query.search[].title` into
  the canonical `/wiki/` locator and strips the `<span class="searchmatch">` markup from
  `query.search[].snippet`; authority `SECONDARY`.
* **Stack Exchange** — `GET https://api.stackexchange.com/2.3/search/advanced` with `order`, `sort`,
  `q`, `site=stackoverflow`, `pagesize` and `filter=withbody`. Normalises `items[].title` (the API
  HTML-escapes it), `items[].link` and `items[].body`; authority `SECONDARY`. The envelope's
  `quota_remaining` and `backoff` fields are read as limit signals, because the API reports both on
  successful response.
* **Brave** — `GET https://api.search.brave.com/res/v1/web/search` with `q` and `count`, and the
  credential in `X-Subscription-Token`. Normalises `web.results[].title`, `url` and `description`;
  authority `SECONDARY`, because a broad-web index cannot assert that a page is official
  documentation before it is evaluated.

Three rules are shared and deliberate.

* **A hit that cannot be read is dropped and counted.** A record with no title, no usable locator or
  a locator for another scheme cannot become a `SearchResult`, so it is removed and the outcome
  records `MALFORMED_RESPONSE` rather than pointing at a page nobody published. A hit past the
  query's own limit is counted in `dropped_results`, so a truncated provider is never reported as a
  complete one (D-24 "10 results/query").
* **A provider condition is a value, not an exception.** A 429, a quota envelope, an unexpected
  status, a non-JSON body and a transport failure all come back from the shared transport as a typed
  `SearchLimitReason`, and the adapter returns an empty outcome carrying it. Plan section 7.6 needs
  exactly that: a free-tier refusal is a `limited` pack, not a paid fallback and not a fabrication.
* **The credential never leaves the request header.** The Brave token is held as a `pydantic`
  `SecretStr`, read once when the request headers are built, and never placed in a result, a limit,
  an error or a log line. No adapter here logs at all.

Every adapter is constructed with a shared `SearchHttp`, so one `httpx` client and one URL-hash
cache serve a whole family; a repeat search inside the cache window makes no request (D-24).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final
from urllib.parse import quote

from pydantic import SecretStr

from roleward.adapters.search.http import (
    SearchHttp,
    absolute_locator,
    int_field,
    items_of,
    mapping_of,
    normalise_provider_text,
)
from roleward.engine.contracts.notebook import SourceAuthority
from roleward.engine.ports.search import (
    MAX_SNIPPET_CHARS,
    MAX_TITLE_CHARS,
    PublicSearchQuery,
    SearchLimit,
    SearchLimitReason,
    SearchOutcome,
    SearchProvider,
    SearchProviderName,
    SearchResult,
    canonicalise_search_url,
)

#: Microsoft Learn's documented search endpoint and the origin its relative links resolve against.
LEARN_SEARCH_ENDPOINT: Final[str] = "https://learn.microsoft.com/api/search"
LEARN_ORIGIN: Final[str] = "https://learn.microsoft.com"

#: Locale Learn is asked for, so a run's language does not depend on the caller's headers.
LEARN_LOCALE: Final[str] = "en-us"

#: MDN's documented search endpoint and origin.
MDN_SEARCH_ENDPOINT: Final[str] = "https://developer.mozilla.org/api/v1/search"
MDN_ORIGIN: Final[str] = "https://developer.mozilla.org"

#: Locale MDN is asked for (its API uses that casing).
MDN_LOCALE: Final[str] = "en-US"

#: The English Wikipedia API endpoint and the origin a page locator is built on.
WIKIPEDIA_API_ENDPOINT: Final[str] = "https://en.wikipedia.org/w/api.php"
WIKIPEDIA_PAGE_ORIGIN: Final[str] = "https://en.wikipedia.org/wiki"

#: Characters a Wikipedia title keeps unencoded in its page locator, matching the site's own links.
WIKIPEDIA_LOCATOR_SAFE: Final[str] = "()/:,"

#: Stack Exchange's documented advanced-search endpoint and the site this adapter searches.
STACK_EXCHANGE_SEARCH_ENDPOINT: Final[str] = "https://api.stackexchange.com/2.3/search/advanced"
STACK_EXCHANGE_SITE: Final[str] = "stackoverflow"

#: Brave's documented web-search endpoint and the header its credential travels in.
BRAVE_SEARCH_ENDPOINT: Final[str] = "https://api.search.brave.com/res/v1/web/search"
BRAVE_TOKEN_HEADER: Final[str] = "X-Subscription-Token"

#: Authority hint each provider earns before its pages are evaluated (LKRES section 4 step 6).
LEARN_AUTHORITY: Final[SourceAuthority] = SourceAuthority.PRIMARY
MDN_AUTHORITY: Final[SourceAuthority] = SourceAuthority.PRIMARY
WIKIPEDIA_AUTHORITY: Final[SourceAuthority] = SourceAuthority.SECONDARY
STACK_EXCHANGE_AUTHORITY: Final[SourceAuthority] = SourceAuthority.SECONDARY
BRAVE_AUTHORITY: Final[SourceAuthority] = SourceAuthority.SECONDARY


class MicrosoftLearnSearchProvider:
    """Microsoft Learn documentation search, the composite's first primary source (D-23).

    Learn's search API answers `results[]` whose `title`, `url` and `description` are the page's own
    metadata, so a hit needs no synthesis: the title is the title, the locator is the page and the
    description is a discovery summary that may never be quoted as page text.
    """

    def __init__(self, http: SearchHttp) -> None:
        """Bind the shared transport.

        Args:
            http: Transport and URL-hash cache shared by the family.
        """
        self._http = http

    @property
    def name(self) -> SearchProviderName:
        """Return this adapter's provider name.

        Returns:
            `SearchProviderName.MICROSOFT_LEARN`.
        """
        return SearchProviderName.MICROSOFT_LEARN

    def search(self, query: PublicSearchQuery, /) -> SearchOutcome:
        """Search Microsoft Learn and normalise its results.

        Args:
            query: Validated public query; its limit becomes Learn's `$top`.

        Returns:
            The normalised hits ordered by the API's own relevance, or an empty outcome carrying the
            reason the exchange failed.
        """
        fetched = self._http.fetch_json(
            LEARN_SEARCH_ENDPOINT,
            {"search": query.text, "$top": str(query.limit), "locale": LEARN_LOCALE},
        )
        if fetched.failure is not None:
            return _limited(self.name, query, fetched.failure)
        document = fetched.require_document()
        entries = items_of(document, "results")
        if entries is None:
            return _limited(self.name, query, SearchLimitReason.MALFORMED_RESPONSE)
        parsed = _build_hits(
            provider=self.name,
            query=query,
            entries=entries,
            authority=LEARN_AUTHORITY,
            title_key="title",
            locator_key="url",
            snippet_key="description",
            origin=LEARN_ORIGIN,
        )
        return _outcome(self.name, query, parsed)


class MdnSearchProvider:
    """MDN Web Docs search, the composite's second primary source (D-23).

    MDN's search API answers `documents[]`; older responses carry a site-relative `mdn_url` instead
    of an absolute `url`, so the adapter completes a relative locator against the site origin rather
    than dropping a usable page.
    """

    def __init__(self, http: SearchHttp) -> None:
        """Bind the shared transport.

        Args:
            http: Transport and URL-hash cache shared by the family.
        """
        self._http = http

    @property
    def name(self) -> SearchProviderName:
        """Return this adapter's provider name.

        Returns:
            `SearchProviderName.MDN`.
        """
        return SearchProviderName.MDN

    def search(self, query: PublicSearchQuery, /) -> SearchOutcome:
        """Search MDN and normalise its results.

        Args:
            query: Validated public query; its limit becomes MDN's `size`.

        Returns:
            The normalised hits in the API's own order, or an empty outcome carrying the reason the
            exchange failed.
        """
        fetched = self._http.fetch_json(
            MDN_SEARCH_ENDPOINT,
            {"q": query.text, "locale": MDN_LOCALE, "size": str(query.limit)},
        )
        if fetched.failure is not None:
            return _limited(self.name, query, fetched.failure)
        document = fetched.require_document()
        entries = items_of(document, "documents")
        if entries is None:
            return _limited(self.name, query, SearchLimitReason.MALFORMED_RESPONSE)
        parsed = _build_hits(
            provider=self.name,
            query=query,
            entries=entries,
            authority=MDN_AUTHORITY,
            title_key="title",
            locator_key="url",
            snippet_key="summary",
            origin=MDN_ORIGIN,
            fallback_locator_key="mdn_url",
        )
        return _outcome(self.name, query, parsed)


class WikipediaSearchProvider:
    """English Wikipedia search, a secondary source that supplements rather than replaces docs.

    The MediaWiki API answers `query.search[]` with a `title` and a `snippet` whose matched terms
    wrapped in `<span class="searchmatch">`; the adapter builds the canonical `/wiki/` locator from
    the title and strips the markup, so the learner sees the words and not the provider's HTML.
    """

    def __init__(self, http: SearchHttp) -> None:
        """Bind the shared transport.

        Args:
            http: Transport and URL-hash cache shared by the family.
        """
        self._http = http

    @property
    def name(self) -> SearchProviderName:
        """Return this adapter's provider name.

        Returns:
            `SearchProviderName.WIKIPEDIA`.
        """
        return SearchProviderName.WIKIPEDIA

    def search(self, query: PublicSearchQuery, /) -> SearchOutcome:
        """Search Wikipedia and normalise its results.

        Args:
            query: Validated public query; its limit becomes the API's `srlimit`.

        Returns:
            The normalised hits in the API's own relevance order, or an empty outcome carrying the
            reason the exchange failed.
        """
        fetched = self._http.fetch_json(
            WIKIPEDIA_API_ENDPOINT,
            {
                "action": "query",
                "list": "search",
                "srsearch": query.text,
                "srlimit": str(query.limit),
                "srprop": "snippet",
                "format": "json",
                "formatversion": "2",
                "utf8": "1",
            },
        )
        if fetched.failure is not None:
            return _limited(self.name, query, fetched.failure)
        document = fetched.require_document()
        envelope = mapping_of(document.get("query"))
        if envelope is None:
            return _limited(self.name, query, SearchLimitReason.MALFORMED_RESPONSE)
        entries = items_of(envelope, "search")
        if entries is None:
            return _limited(self.name, query, SearchLimitReason.MALFORMED_RESPONSE)
        hits: list[SearchResult] = []
        unreadable = 0
        over_cap = 0
        for entry in entries:
            record = mapping_of(entry)
            # Wikipedia publishes no locator, so the page address is derived from the title; only a
            # record whose title yields one can become a hit.
            title = normalise_provider_text(
                None if record is None else record.get("title"), MAX_TITLE_CHARS
            )
            locator = None if not title else _wikipedia_page_locator(title)
            if record is None or locator is None:
                unreadable += 1
                continue
            if len(hits) >= query.limit:
                over_cap += 1
                continue
            hit = _hit(
                provider=self.name,
                query=query,
                rank=len(hits) + 1,
                title=record.get("title"),
                locator=locator,
                snippet=record.get("snippet"),
                authority=WIKIPEDIA_AUTHORITY,
            )
            if hit is None:
                unreadable += 1
                continue
            hits.append(hit)
        return _outcome(
            self.name,
            query,
            ParsedHits(results=tuple(hits), unreadable=unreadable, over_cap=over_cap),
        )


class StackExchangeSearchProvider:
    """Stack Overflow search through the Stack Exchange API, a secondary Q&A source.

    The API reports `quota_remaining` and, after a throttle, `backoff` on a *successful* response,
    so the adapter reads both as limit signals instead of only reacting to a 429: a run that spent
    the last of its free requests says so, and a run told to back off records the throttle beside
    the hits it did receive.
    """

    def __init__(self, http: SearchHttp) -> None:
        """Bind the shared transport.

        Args:
            http: Transport and URL-hash cache shared by the family.
        """
        self._http = http

    @property
    def name(self) -> SearchProviderName:
        """Return this adapter's provider name.

        Returns:
            `SearchProviderName.STACK_EXCHANGE`.
        """
        return SearchProviderName.STACK_EXCHANGE

    def search(self, query: PublicSearchQuery, /) -> SearchOutcome:
        """Search Stack Overflow and normalise its results.

        Args:
            query: Validated public query; its limit becomes the API's `pagesize`.

        Returns:
            The normalised hits in the API's own relevance order with any quota or throttle signal
            recorded beside them, or an empty outcome carrying the reason the exchange failed.
        """
        fetched = self._http.fetch_json(
            STACK_EXCHANGE_SEARCH_ENDPOINT,
            {
                "order": "desc",
                "sort": "relevance",
                "q": query.text,
                "site": STACK_EXCHANGE_SITE,
                "pagesize": str(query.limit),
                # `withbody` is what gives a hit the question text that becomes its discovery
                # snippet; the default filter has no body at all.
                "filter": "withbody",
            },
        )
        if fetched.failure is not None:
            return _limited(self.name, query, fetched.failure)
        document = fetched.require_document()
        entries = items_of(document, "items")
        if entries is None:
            return _limited(self.name, query, SearchLimitReason.MALFORMED_RESPONSE)
        parsed = _build_hits(
            provider=self.name,
            query=query,
            entries=entries,
            authority=STACK_EXCHANGE_AUTHORITY,
            title_key="title",
            locator_key="link",
            snippet_key="body",
            origin=STACK_EXCHANGE_SEARCH_ENDPOINT,
        )
        limits = list(_loss_limits(self.name, parsed))
        quota = int_field(document, "quota_remaining")
        if quota is not None and quota <= 0:
            limits.append(SearchLimit(self.name, SearchLimitReason.QUOTA_EXHAUSTED))
        if "backoff" in document:
            limits.append(SearchLimit(self.name, SearchLimitReason.RATE_LIMITED))
        return SearchOutcome(
            query=query.text,
            results=parsed.results,
            limits=tuple(limits),
            dropped_results=parsed.unreadable + parsed.over_cap,
        )


class BraveSearchProvider:
    """Brave Web Search, the optional keyed provider (D-23; plan section 7.6).

    Brave is never required and never a fallback for a free-tier refusal: a composition root
    constructs this adapter only when a credential is configured, and `build_search_provider`
    `None` when one is not. The credential is held as a `SecretStr` and read only where the request
    header is built, so no result, limit, error, traceback or log line can carry it.
    """

    def __init__(self, http: SearchHttp, *, api_key: SecretStr | str) -> None:
        """Bind the shared transport and the provider credential.

        Args:
            http: Transport and URL-hash cache shared by the family.
            api_key: Brave subscription token; a `SecretStr` is stored as given and a plain string
                is wrapped in one, so the value is masked in every rendering of the adapter.

        Raises:
            ValueError: If the credential is blank, because a Brave adapter without one would fail
                every request and hide a configuration defect.
        """
        secret = api_key if isinstance(api_key, SecretStr) else SecretStr(api_key)
        if not secret.get_secret_value().strip():
            raise ValueError(
                "the Brave provider needs a subscription token; without one the free composite is "
                "the only configured search family"
            )
        self._http = http
        self._api_key = secret

    @property
    def name(self) -> SearchProviderName:
        """Return this adapter's provider name.

        Returns:
            `SearchProviderName.BRAVE`.
        """
        return SearchProviderName.BRAVE

    def search(self, query: PublicSearchQuery, /) -> SearchOutcome:
        """Search Brave and normalise its results.

        Args:
            query: Validated public query; its limit becomes Brave's `count`.

        Returns:
            The normalised hits in Brave's own relevance order, or an empty outcome carrying the
            reason the exchange failed.
        """
        fetched = self._http.fetch_json(
            BRAVE_SEARCH_ENDPOINT,
            {"q": query.text, "count": str(query.limit)},
            headers={BRAVE_TOKEN_HEADER: self._api_key.get_secret_value()},
        )
        if fetched.failure is not None:
            return _limited(self.name, query, fetched.failure)
        document = fetched.require_document()
        web = document.get("web")
        entries: Sequence[object] = ()
        if web is not None:
            web_document = mapping_of(web)
            if web_document is None:
                return _limited(self.name, query, SearchLimitReason.MALFORMED_RESPONSE)
            listed = items_of(web_document, "results")
            entries = () if listed is None else listed
        parsed = _build_hits(
            provider=self.name,
            query=query,
            entries=entries,
            authority=BRAVE_AUTHORITY,
            title_key="title",
            locator_key="url",
            snippet_key="description",
            origin=BRAVE_SEARCH_ENDPOINT,
        )
        return _outcome(self.name, query, parsed)


@dataclass(frozen=True, slots=True)
class ParsedHits:
    """One provider's result list after normalisation, with what could not be kept counted.

    Attributes:
        results: The readable hits, in the provider's own order and numbered from 1.
        unreadable: How many records could not become a hit, because a record was not an object, a
            title was missing or a locator was not a usable http(s) URL.
        over_cap: How many readable hits the query's own limit removed.
    """

    results: tuple[SearchResult, ...]
    unreadable: int
    over_cap: int


def free_providers(http: SearchHttp) -> tuple[SearchProvider, ...]:
    """Build the four free adapters in the composite's documented priority order.

    Args:
        http: Transport and cache shared by the whole family, so one client and one cache serve all
            four providers.

    Returns:
        Learn, MDN, Wikipedia and Stack Exchange, in that order (D-23; LKRES section 4 step 6).
    """
    return (
        MicrosoftLearnSearchProvider(http),
        MdnSearchProvider(http),
        WikipediaSearchProvider(http),
        StackExchangeSearchProvider(http),
    )


def _build_hits(
    *,
    provider: SearchProviderName,
    query: PublicSearchQuery,
    entries: Sequence[object],
    authority: SourceAuthority,
    title_key: str,
    locator_key: str,
    snippet_key: str,
    origin: str,
    fallback_locator_key: str | None = None,
) -> ParsedHits:
    """Turn one provider's result list into normalised hits, counting what it could not keep.

    Args:
        provider: Provider the entries came from.
        query: Query the entries answer; its limit caps how many hits survive.
        entries: Result list exactly as the provider returned it.
        authority: Authority hint the provider earns.
        title_key: Field holding the page title.
        locator_key: Field holding the page locator.
        snippet_key: Field holding the discovery summary.
        origin: Provider origin a relative locator resolves against.
        fallback_locator_key: Alternative locator field for a provider that publishes two, for
            example MDN's site-relative `mdn_url`.

    Returns:
        The readable hits numbered from 1 in the provider's own order, plus the counts of records
        that could not become a hit and of readable hits the query's limit removed.
    """
    # One pass over the provider's own order: a record that cannot become a hit is dropped and
    # counted, and a readable hit past the query's limit is counted rather than kept.
    hits: list[SearchResult] = []
    unreadable = 0
    over_cap = 0
    for entry in entries:
        record = mapping_of(entry)
        locator = _entry_locator(record, locator_key, fallback_locator_key, origin)
        if record is None or locator is None:
            unreadable += 1
            continue
        if len(hits) >= query.limit:
            over_cap += 1
            continue
        hit = _hit(
            provider=provider,
            query=query,
            rank=len(hits) + 1,
            title=record.get(title_key),
            locator=locator,
            snippet=record.get(snippet_key),
            authority=authority,
        )
        if hit is None:
            unreadable += 1
            continue
        hits.append(hit)
    return ParsedHits(results=tuple(hits), unreadable=unreadable, over_cap=over_cap)


def _entry_locator(
    record: Mapping[str, object] | None,
    locator_key: str,
    fallback_locator_key: str | None,
    origin: str,
) -> str | None:
    """Read the canonical locator of one result record.

    Args:
        record: One entry of a provider's result list, or `None` when the entry was not an object.
        locator_key: Field holding the page locator.
        fallback_locator_key: Alternative locator field, or `None` for a provider with one.
        origin: Provider origin a relative locator resolves against.

    Returns:
        The canonical https locator, or `None` when the record carries no usable one.
    """
    if record is None:
        return None
    candidates = [record.get(locator_key)]
    if fallback_locator_key is not None:
        candidates.append(record.get(fallback_locator_key))
    for candidate in candidates:
        absolute = absolute_locator(candidate, base=origin)
        if absolute is None:
            continue
        canonical = canonicalise_search_url(absolute)
        if canonical is not None:
            return canonical
    return None


def _hit(
    *,
    provider: SearchProviderName,
    query: PublicSearchQuery,
    rank: int,
    title: object,
    locator: str,
    snippet: object,
    authority: SourceAuthority,
) -> SearchResult | None:
    """Build one normalised hit, or `None` when the record cannot become a usable one.

    Args:
        provider: Provider the record came from.
        query: Query the record answers.
        rank: The record's 1-based position among the hits kept so far.
        title: Raw title field from the response.
        locator: Canonical locator already resolved for the record.
        snippet: Raw summary field from the response.
        authority: Authority hint the provider earns.

    Returns:
        The normalised hit, or `None` when the title is missing or not printable text. A hit with no
        summary is still a hit: `snippet` is the empty string rather than text nobody wrote.
    """
    clean_title = normalise_provider_text(title, MAX_TITLE_CHARS)
    if not clean_title:
        return None
    return SearchResult(
        provider=provider,
        query=query.text,
        rank=rank,
        title=clean_title,
        url=locator,
        snippet=normalise_provider_text(snippet, MAX_SNIPPET_CHARS),
        authority=authority,
    )


def _limited(
    provider: SearchProviderName, query: PublicSearchQuery, reason: SearchLimitReason
) -> SearchOutcome:
    """Build the outcome of a provider that answered nothing usable.

    Args:
        provider: Provider that failed.
        query: Query it failed to answer.
        reason: Closed reason the exchange produced no result.

    Returns:
        An outcome with no results and exactly one limit, so nothing is invented to fill the gap.
    """
    return SearchOutcome(query=query.text, results=(), limits=(SearchLimit(provider, reason),))


def _outcome(
    provider: SearchProviderName, query: PublicSearchQuery, parsed: ParsedHits
) -> SearchOutcome:
    """Turn parsed hits and their losses into one provider outcome.

    Args:
        provider: Provider the hits came from.
        query: Query the hits answer.
        parsed: Normalised hits with the counts of what was not kept.

    Returns:
        The outcome, carrying `MALFORMED_RESPONSE` when a record could not be read and the number of
        readable hits the limit removed, so neither loss is silent.
    """
    return SearchOutcome(
        query=query.text,
        results=parsed.results,
        limits=_loss_limits(provider, parsed),
        dropped_results=parsed.over_cap + parsed.unreadable,
    )


def _loss_limits(provider: SearchProviderName, parsed: ParsedHits) -> tuple[SearchLimit, ...]:
    """Return the limit a parsed result list earned by dropping an unreadable record.

    Args:
        provider: Provider the records came from.
        parsed: Normalised hits and their counts.

    Returns:
        One `MALFORMED_RESPONSE` limit when a record could not be read, otherwise nothing. A record
        dropped by the cap is counted in `dropped_results` instead, because a truncation is a cap
        outcome rather than a provider failure.
    """
    if not parsed.unreadable:
        return ()
    return (SearchLimit(provider, SearchLimitReason.MALFORMED_RESPONSE),)


def _wikipedia_page_locator(title: str) -> str | None:
    """Build the canonical Wikipedia page locator of one search result title.

    Args:
        title: Article title as the API returned it, for example `Asynchronous I/O`.

    Returns:
        The canonical `/wiki/` locator, or `None` when the title cannot be turned into one. Spaces
        become underscores as Wikipedia's own links do, and the characters its links leave unencoded
        stay readable so a title and its link share one canonical form.
    """
    encoded = quote(title.replace(" ", "_"), safe=WIKIPEDIA_LOCATOR_SAFE)
    if not encoded:
        return None
    return canonicalise_search_url(f"{WIKIPEDIA_PAGE_ORIGIN}/{encoded}")
