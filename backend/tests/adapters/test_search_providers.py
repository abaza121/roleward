"""Offline adapter tests for the free search composite and the optional Brave provider.

Plan section 7.6 (`SEARCH.01`, D-23, D-24) requires one provider-neutral `SearchProvider` whose
default is a keyless composite of Microsoft Learn, MDN, Wikipedia and Stack Exchange, with Brave
optional when a credential is configured. These tests prove the seven properties the card names, and
they prove them without a network: every request is answered by an in-memory `httpx.MockTransport`,
so the suite's autouse network guard stays enabled and one test additionally makes socket
construction impossible.

What is covered, and why each case exists:

* one normalised result shape — every provider yields the same seven fields, and an extra JSON field
  in a provider's response never reaches the result;
* dedupe by canonical URL — the same page from two providers is one hit whose survivor and dropped
  copies are named, and canonicalisation strips tracking parameters and normalises scheme, host and
  trailing slash;
* caps — 3 topics, 3 queries per topic and 10 results per query are enforced, exceeding one is a
  typed refusal, and a truncation is counted;
* the URL-hash cache — a repeat search inside the window makes no request, the key is a URL digest
  and not the query text, and an expired entry is fetched again;
* failures are `limited` — a 429, a quota message, a malformed body, an unexpected content type
  and a transport error each become a closed reason beside whatever valid hits arrived, never an
  invented result;
* no key for the free composite — the free family works with none, and the Brave adapter exists only
  when a credential is configured;
* no private field and no leaked credential — the query type has no field for one, an unknown field
  is a `TypeError`, and a credential reaches neither a log line, a result nor an error.

Every fixture is synthetic: hosts are the providers' real endpoints because the request shape is
what the test checks, while the titles, snippets, page paths and credential are invented strings. No
test reads a real page, uses a real account or makes a live call.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import socket
from collections.abc import Callable, Mapping
from typing import Final

import httpx
import pytest

from roleward.adapters.search import (
    DEFAULT_CACHE_WINDOW_SECONDS,
    DEFAULT_TIMEOUT_SECONDS,
    MAX_TIMEOUT_SECONDS,
    BraveSearchProvider,
    FreeSearchComposite,
    SearchHttp,
    UrlHashCache,
    build_search_provider,
    free_search_provider,
)
from roleward.adapters.search.providers import (
    BRAVE_SEARCH_ENDPOINT,
    BRAVE_TOKEN_HEADER,
    LEARN_SEARCH_ENDPOINT,
    MDN_SEARCH_ENDPOINT,
    STACK_EXCHANGE_SEARCH_ENDPOINT,
    WIKIPEDIA_API_ENDPOINT,
    free_providers,
)
from roleward.api.settings import (
    DEFAULT_SEARCH_TIMEOUT_SECONDS,
    MAX_SEARCH_TIMEOUT_SECONDS,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.notebook import SourceAuthority
from roleward.engine.ports.search import (
    MAX_QUERIES_PER_TOPIC,
    MAX_RESULTS_PER_QUERY,
    MAX_TOPICS_PER_RUN,
    PUBLIC_QUERY_FIELDS,
    REFUSAL_CODES,
    SEARCH_POLICY_VERSION,
    PublicSearchQuery,
    SearchDuplicate,
    SearchLimit,
    SearchLimitReason,
    SearchOutcome,
    SearchProviderName,
    SearchRefusal,
    SearchRequest,
    SearchRequestError,
    SearchResult,
    build_public_search_query,
    build_search_request,
    canonicalise_search_url,
    dedupe_results,
    url_hash,
)

#: Hosts of the five allowlisted endpoints, which is what the double routes on.
LEARN_HOST: Final[str] = "learn.microsoft.com"
MDN_HOST: Final[str] = "developer.mozilla.org"
WIKIPEDIA_HOST: Final[str] = "en.wikipedia.org"
STACK_EXCHANGE_HOST: Final[str] = "api.stackexchange.com"
BRAVE_HOST: Final[str] = "api.search.brave.com"

#: One synthetic public query, reused wherever a single search is enough.
QUERY_TEXT: Final[str] = "python asyncio task cancellation"

#: One synthetic public topic label for that query.
TOPIC: Final[str] = "Python async tasks"

#: A synthetic credential planted so a test can prove it never leaves the request header.
SYNTHETIC_CREDENTIAL: Final[str] = "synthetic-brave-token-not-a-real-key"

#: Marker planted in provider fields the contract does not own, to prove none of them leaks.
LEAK_MARKER: Final[str] = "ROLEWARD_SEARCH_LEAK_MARKER_7c1d"

#: Synthetic page locators, one per provider. None is a real page.
LEARN_PAGE: Final[str] = "https://learn.microsoft.com/en-us/dotnet/api/synthetic-async-task"
MDN_PAGE: Final[str] = "https://developer.mozilla.org/en-US/docs/Web/API/SyntheticPromise"
WIKIPEDIA_TITLE: Final[str] = "Synthetic asynchronous input/output"
STACK_EXCHANGE_PAGE: Final[str] = "https://stackoverflow.com/questions/1000001/synthetic-async"
BRAVE_PAGE: Final[str] = "https://synthetic-search.example.test/async-guide"

#: The seven fields a normalised hit may carry and no others (plan section 7.6).
RESULT_FIELDS: Final[frozenset[str]] = frozenset(
    {"provider", "query", "rank", "title", "url", "snippet", "authority"}
)

#: Field names the port's query type must never adopt (LK-06).
PRIVATE_FIELD_NAMES: Final[tuple[str, ...]] = (
    "candidate",
    "candidate_name",
    "cv",
    "employer",
    "note",
    "notes",
    "answer",
    "scope",
)

#: One route: a synthetic provider's answer to one request.
type Route = Callable[[httpx.Request], httpx.Response]


class SearchEndpoints:
    """In-memory provider endpoints that record every request and answer from a route table.

    The double stands in for the five allowlisted hosts, so a test can assert both the request shape
    and the number of requests without a socket. An unrouted host raises, which turns a typo in a
    request URL into a test failure instead of a silent extra call.
    """

    def __init__(self, routes: Mapping[str, Route]) -> None:
        """Bind one route per host.

        Args:
            routes: Host name to the answer that host gives, for example `{LEARN_HOST: route}`.
        """
        self._routes = dict(routes)
        self._requests: list[httpx.Request] = []

    @property
    def requests(self) -> tuple[httpx.Request, ...]:
        """Return every request the double answered, in order.

        Returns:
            The recorded requests, so a test can assert a count, a host or a header.
        """
        return tuple(self._requests)

    def count(self, host: str) -> int:
        """Return how many requests one host received.

        Args:
            host: Provider host name.

        Returns:
            The number of recorded requests to that host.
        """
        return sum(1 for request in self._requests if request.url.host == host)

    def handler(self, request: httpx.Request) -> httpx.Response:
        """Answer one request from the route table.

        Args:
            request: Request the adapter built.

        Returns:
            The route's synthetic response.

        Raises:
            AssertionError: If no route is registered for the request's host, which would otherwise
                let a wrongly built request pass unnoticed.
        """
        route = self._routes.get(request.url.host)
        if route is None:
            raise AssertionError(f"no synthetic route for host {request.url.host}")
        self._requests.append(request)
        return route(request)


def json_response(
    payload: Mapping[str, object], *, status: int = 200, media_type: str = "application/json"
) -> httpx.Response:
    """Build one synthetic JSON response.

    Args:
        payload: Document body.
        status: HTTP status code.
        media_type: Declared media type, so a test can simulate an HTML error page or a plain-text
            refusal while the body stays JSON.

    Returns:
        The response the double hands back.
    """
    return httpx.Response(
        status,
        headers={"content-type": f"{media_type}; charset=utf-8"},
        content=json.dumps(payload).encode("utf-8"),
    )


def fixed(payload: Mapping[str, object], *, status: int = 200) -> Route:
    """Build a route that always answers the same document.

    Args:
        payload: Document body.
        status: HTTP status code.

    Returns:
        A route answering every request with that document.
    """

    def route(_request: httpx.Request) -> httpx.Response:
        """Answer one request with the fixed document."""
        return json_response(payload, status=status)

    return route


def failing(error: Exception) -> Route:
    """Build a route that fails below HTTP, as a refused connection does.

    Args:
        error: The transport error to raise.

    Returns:
        A route that raises it.
    """

    def route(_request: httpx.Request) -> httpx.Response:
        """Raise the configured transport error."""
        raise error

    return route


def raw(body: bytes, *, media_type: str = "application/json", status: int = 200) -> Route:
    """Build a route that answers one exact body, for a response that is not the expected shape.

    Args:
        body: Response body exactly as the provider would send it.
        media_type: Declared media type.
        status: HTTP status code.

    Returns:
        A route answering every request with that body.
    """

    def route(_request: httpx.Request) -> httpx.Response:
        """Answer one request with the configured body."""
        return httpx.Response(status, headers={"content-type": media_type}, content=body)

    return route


def learn_body(*hits: Mapping[str, object]) -> Mapping[str, object]:
    """Build one Microsoft Learn search document.

    Args:
        hits: Synthetic result records.

    Returns:
        The document Learn's endpoint answers with.
    """
    return {"results": list(hits), "count": len(hits)}


def learn_hit(title: str, url: str, description: str) -> dict[str, object]:
    """Build one synthetic Microsoft Learn result record.

    Args:
        title: Page title.
        url: Page locator as the API returns it.
        description: Discovery summary.

    Returns:
        The record, including two fields the contract does not own so a leak would be visible.
    """
    return {
        "title": title,
        "url": url,
        "description": description,
        "internal_score": LEAK_MARKER,
        "tracking_id": LEAK_MARKER,
    }


def mdn_body(*hits: Mapping[str, object]) -> Mapping[str, object]:
    """Build one MDN search document.

    Args:
        hits: Synthetic document records.

    Returns:
        The document MDN's endpoint answers with.
    """
    return {"documents": list(hits), "metadata": {"took": 1, "leak": LEAK_MARKER}}


def mdn_hit(
    title: str, summary: str, *, url: str | None = None, mdn_url: str | None = None
) -> dict[str, object]:
    """Build one synthetic MDN document record.

    Args:
        title: Page title.
        summary: Discovery summary.
        url: Absolute locator, when the response carries one.
        mdn_url: Site-relative locator, as older responses carry it.

    Returns:
        The record, including a field the contract does not own.
    """
    record: dict[str, object] = {"title": title, "summary": summary, "highlight": LEAK_MARKER}
    if url is not None:
        record["url"] = url
    if mdn_url is not None:
        record["mdn_url"] = mdn_url
    return record


def wikipedia_body(*hits: Mapping[str, object]) -> Mapping[str, object]:
    """Build one Wikipedia search document.

    Args:
        hits: Synthetic search records.

    Returns:
        The document the MediaWiki API answers with.
    """
    return {"batchcomplete": "", "query": {"search": list(hits)}, "leak": LEAK_MARKER}


def wikipedia_hit(title: str, snippet: str) -> dict[str, object]:
    """Build one synthetic Wikipedia search record.

    Args:
        title: Article title.
        snippet: Snippet with the markup the API really adds around matched terms.

    Returns:
        The record, including fields the contract does not own.
    """
    return {"title": title, "snippet": snippet, "pageid": 1, "timestamp": LEAK_MARKER}


def stack_body(*hits: Mapping[str, object], quota_remaining: int = 250) -> Mapping[str, object]:
    """Build one Stack Exchange search document.

    Args:
        hits: Synthetic question records.
        quota_remaining: Remaining free requests the envelope reports.

    Returns:
        The document the Stack Exchange API answers with.
    """
    return {
        "items": list(hits),
        "has_more": False,
        "quota_max": 300,
        "quota_remaining": quota_remaining,
    }


def stack_hit(title: str, link: str, body: str) -> dict[str, object]:
    """Build one synthetic Stack Exchange question record.

    Args:
        title: Question title, HTML-escaped as the API returns it.
        link: Question locator.
        body: Question body markup.

    Returns:
        The record, including fields the contract does not own.
    """
    return {"title": title, "link": link, "body": body, "score": 4, "leak": LEAK_MARKER}


def brave_body(*hits: Mapping[str, object]) -> Mapping[str, object]:
    """Build one Brave web-search document.

    Args:
        hits: Synthetic web result records.

    Returns:
        The document Brave answers with.
    """
    return {"web": {"results": list(hits), "leak": LEAK_MARKER}, "query": {"leak": LEAK_MARKER}}


def brave_hit(title: str, url: str, description: str) -> dict[str, object]:
    """Build one synthetic Brave web result.

    Args:
        title: Page title.
        url: Page locator.
        description: Discovery summary.

    Returns:
        The record, including fields the contract does not own.
    """
    return {"title": title, "url": url, "description": description, "extra_snippets": [LEAK_MARKER]}


def default_routes(**overrides: Route) -> dict[str, Route]:
    """Build one route per provider host, with the four free providers answering one hit each.

    Args:
        **overrides: Host-keyed replacements, for example `learn=route`. The keyword names are the
            provider shorthands so a test can replace exactly one answer.

    Returns:
        The route table for `SearchEndpoints`.

    Raises:
        ValueError: If an override names a host that is not part of the family.
    """
    routes: dict[str, Route] = {
        LEARN_HOST: fixed(
            learn_body(learn_hit("Synthetic async task", LEARN_PAGE, "Synthetic summary"))
        ),
        MDN_HOST: fixed(mdn_body(mdn_hit("Synthetic promise", "Synthetic summary", url=MDN_PAGE))),
        WIKIPEDIA_HOST: fixed(
            wikipedia_body(wikipedia_hit(WIKIPEDIA_TITLE, "Synthetic <b>snippet</b>."))
        ),
        STACK_EXCHANGE_HOST: fixed(
            stack_body(
                stack_hit(
                    "Synthetic &quot;async&quot; question", STACK_EXCHANGE_PAGE, "<p>Body</p>"
                )
            )
        ),
        BRAVE_HOST: fixed(
            brave_body(brave_hit("Synthetic guide", BRAVE_PAGE, "Synthetic summary"))
        ),
    }
    for name, route in overrides.items():
        host = {
            "learn": LEARN_HOST,
            "mdn": MDN_HOST,
            "wikipedia": WIKIPEDIA_HOST,
            "stack": STACK_EXCHANGE_HOST,
            "brave": BRAVE_HOST,
        }.get(name)
        if host is None:
            raise ValueError(f"{name} is not one of the five synthetic provider hosts")
        routes[host] = route
    return routes


def endpoints(**overrides: Route) -> SearchEndpoints:
    """Build the double with the default synthetic routes and any replacement.

    Args:
        **overrides: Host-keyed route replacements.

    Returns:
        The double to hand to `SearchHttp.build`.
    """
    return SearchEndpoints(default_routes(**overrides))


def http_over(
    endpoints_double: SearchEndpoints,
    *,
    cache_window_seconds: float = DEFAULT_CACHE_WINDOW_SECONDS,
    clock: Callable[[], float] | None = None,
) -> SearchHttp:
    """Build one search transport over the double's mocked transport.

    Args:
        endpoints_double: Synthetic provider endpoints.
        cache_window_seconds: How long one cached document stays readable.
        clock: Optional monotonic clock, so a test can step the cache window.

    Returns:
        A transport that contacts only the double.
    """
    return SearchHttp.build(
        transport=httpx.MockTransport(endpoints_double.handler),
        cache_window_seconds=cache_window_seconds,
        clock=clock,
    )


def composite_over(endpoints_double: SearchEndpoints) -> FreeSearchComposite:
    """Build the free composite over the double's mocked transport.

    Args:
        endpoints_double: Synthetic provider endpoints.

    Returns:
        The composite of the four free adapters.
    """
    return free_search_provider(http_over(endpoints_double))


def query(*, text: str = QUERY_TEXT, limit: int = MAX_RESULTS_PER_QUERY) -> PublicSearchQuery:
    """Build one public query with the synthetic defaults.

    Args:
        text: Query text.
        limit: Most results the query may keep.

    Returns:
        The validated query.
    """
    return PublicSearchQuery(topic=TOPIC, text=text, limit=limit)


def test_every_provider_yields_the_same_seven_fields_and_no_extra_ones() -> None:
    """One normalised shape: seven fields, and a provider's extra JSON fields never reach a hit."""
    outcome = composite_over(endpoints()).search(query())

    assert RESULT_FIELDS == frozenset(field.name for field in dataclasses.fields(SearchResult))
    assert {result.provider for result in outcome.results} == {
        SearchProviderName.MICROSOFT_LEARN,
        SearchProviderName.MDN,
        SearchProviderName.WIKIPEDIA,
        SearchProviderName.STACK_EXCHANGE,
    }
    for result in outcome.results:
        assert frozenset(dataclasses.asdict(result)) == RESULT_FIELDS
        assert result.query == QUERY_TEXT
        assert LEAK_MARKER not in repr(dataclasses.asdict(result))

    # The provider's own markup and entities are normalised out of the discovery text.
    wikipedia = next(r for r in outcome.results if r.provider is SearchProviderName.WIKIPEDIA)
    assert wikipedia.title == WIKIPEDIA_TITLE
    assert wikipedia.snippet == "Synthetic snippet."
    stack = next(r for r in outcome.results if r.provider is SearchProviderName.STACK_EXCHANGE)
    assert stack.title == 'Synthetic "async" question'
    assert stack.snippet == "Body"


def test_each_provider_sends_its_documented_request() -> None:
    """Each adapter asks its own endpoint with its own parameters and no credential."""
    double = endpoints()

    for adapter in free_providers(http_over(double)):
        adapter.search(query())

    by_host = {request.url.host: request for request in double.requests}
    assert set(by_host) == {LEARN_HOST, MDN_HOST, WIKIPEDIA_HOST, STACK_EXCHANGE_HOST}

    learn = by_host[LEARN_HOST]
    assert str(learn.url).startswith(LEARN_SEARCH_ENDPOINT)
    assert learn.url.params["search"] == QUERY_TEXT
    assert learn.url.params["$top"] == str(MAX_RESULTS_PER_QUERY)
    assert learn.url.params["locale"] == "en-us"

    mdn = by_host[MDN_HOST]
    assert str(mdn.url).startswith(MDN_SEARCH_ENDPOINT)
    assert mdn.url.params["q"] == QUERY_TEXT
    assert mdn.url.params["size"] == str(MAX_RESULTS_PER_QUERY)
    assert mdn.url.params["locale"] == "en-US"

    wikipedia = by_host[WIKIPEDIA_HOST]
    assert str(wikipedia.url).startswith(WIKIPEDIA_API_ENDPOINT)
    assert wikipedia.url.params["srsearch"] == QUERY_TEXT
    assert wikipedia.url.params["srlimit"] == str(MAX_RESULTS_PER_QUERY)
    assert wikipedia.url.params["format"] == "json"
    assert wikipedia.url.params["list"] == "search"

    stack = by_host[STACK_EXCHANGE_HOST]
    assert str(stack.url).startswith(STACK_EXCHANGE_SEARCH_ENDPOINT)
    assert stack.url.params["q"] == QUERY_TEXT
    assert stack.url.params["pagesize"] == str(MAX_RESULTS_PER_QUERY)
    assert stack.url.params["site"] == "stackoverflow"

    for request in double.requests:
        assert request.headers["accept"] == "application/json"
        assert request.headers["user-agent"].startswith("RolewardSearch/")
        assert "authorization" not in request.headers
        assert BRAVE_TOKEN_HEADER.lower() not in request.headers


@pytest.mark.parametrize(
    ("locator", "expected"),
    [
        (
            "HTTPS://WWW.Example.Test/Docs/Page/?utm_source=newsletter&b=2&a=1#section",
            "https://example.test/Docs/Page?a=1&b=2",
        ),
        ("http://example.test/docs/page/", "https://example.test/docs/page"),
        ("https://example.test:443/docs/page", "https://example.test/docs/page"),
        ("https://example.test:8443/docs/page", "https://example.test:8443/docs/page"),
        ("https://example.test/docs/page?fbclid=x&gclid=y", "https://example.test/docs/page"),
        ("https://example.test/", "https://example.test"),
        ("https://example.test", "https://example.test"),
        ("mailto:someone@example.test", None),
        ("javascript:alert(1)", None),
        ("ftp://example.test/docs", None),
        ("https://user:secret@example.test/docs", None),
        ("https://example.test:not-a-port/docs", None),
        ("https://example.test:70000/docs", None),
        ("/docs/page", None),
        ("", None),
    ],
)
def test_canonicalisation_strips_tracking_and_normalises_scheme_host_and_slash(
    locator: str, expected: str | None
) -> None:
    """The canonical rule collapses the spellings two providers really produce."""
    assert canonicalise_search_url(locator) == expected
    if expected is not None:
        # Idempotent: canonicalising a canonical locator changes nothing, so a cache key is stable.
        assert canonicalise_search_url(expected) == expected


def test_the_same_page_from_two_providers_is_one_hit_naming_both() -> None:
    """Dedupe keeps the higher-priority copy and records the dropped provider."""
    double = SearchEndpoints(
        {
            **default_routes(),
            # Learn returns the page with a campaign parameter; MDN returns the same page with a
            # capitalised host and a trailing slash. Both spellings canonicalise to one locator.
            LEARN_HOST: fixed(
                learn_body(
                    learn_hit(
                        "Synthetic async task",
                        f"{LEARN_PAGE}?utm_source=newsletter",
                        "Synthetic summary",
                    )
                )
            ),
            MDN_HOST: fixed(
                mdn_body(
                    mdn_hit(
                        "Same page",
                        "Synthetic summary",
                        url="https://Learn.Microsoft.com/en-us/dotnet/api/synthetic-async-task/",
                    )
                )
            ),
        }
    )

    outcome = composite_over(double).search(query())

    matching = [result for result in outcome.results if result.url == LEARN_PAGE]
    assert len(matching) == 1
    assert matching[0].provider is SearchProviderName.MICROSOFT_LEARN
    assert outcome.duplicates == (
        SearchDuplicate(
            canonical_url=LEARN_PAGE,
            kept=SearchProviderName.MICROSOFT_LEARN,
            dropped=(SearchProviderName.MDN,),
        ),
    )


def test_dedupe_keeps_primary_authority_over_a_secondary_summary() -> None:
    """The survivor of a page is the official documentation copy, not the encyclopaedia one."""
    wiki = SearchResult(
        provider=SearchProviderName.WIKIPEDIA,
        query=QUERY_TEXT,
        rank=1,
        title="Synthetic article",
        url=LEARN_PAGE,
        snippet="Synthetic summary",
        authority=SourceAuthority.SECONDARY,
    )
    official = SearchResult(
        provider=SearchProviderName.MICROSOFT_LEARN,
        query=QUERY_TEXT,
        rank=2,
        title="Synthetic documentation",
        url=LEARN_PAGE,
        snippet="Synthetic summary",
        authority=SourceAuthority.PRIMARY,
    )

    deduped = dedupe_results([wiki, official])

    assert deduped.results == (official,)
    assert deduped.duplicates[0].kept is SearchProviderName.MICROSOFT_LEARN
    assert deduped.duplicates[0].dropped == (SearchProviderName.WIKIPEDIA,)


def test_a_request_inside_the_caps_is_accepted_and_one_over_them_is_refused() -> None:
    """Three topics of three queries are the budget; a fourth of either is a typed refusal."""
    accepted = build_search_request(
        [
            {"topic": f"Topic {topic}", "text": f"query text {topic} {index}"}
            for topic in range(MAX_TOPICS_PER_RUN)
            for index in range(MAX_QUERIES_PER_TOPIC)
        ]
    )
    assert len(accepted.queries) == MAX_TOPICS_PER_RUN * MAX_QUERIES_PER_TOPIC
    assert len(accepted.topics) == MAX_TOPICS_PER_RUN

    with pytest.raises(SearchRequestError) as too_many_topics:
        build_search_request(
            [
                {"topic": f"Topic {index}", "text": f"query text {index}"}
                for index in range(MAX_TOPICS_PER_RUN + 1)
            ]
        )
    assert too_many_topics.value.kind is SearchRefusal.BUDGET_EXHAUSTED
    assert too_many_topics.value.code is ErrorCode.BUDGET_EXCEEDED
    assert too_many_topics.value.details == {"field": "topics", "limit": MAX_TOPICS_PER_RUN}

    with pytest.raises(SearchRequestError) as too_many_queries:
        build_search_request(
            [
                {"topic": TOPIC, "text": f"query text {index}"}
                for index in range(MAX_QUERIES_PER_TOPIC + 1)
            ]
        )
    assert too_many_queries.value.details == {"field": "queries", "limit": MAX_QUERIES_PER_TOPIC}

    with pytest.raises(SearchRequestError) as too_many_results:
        query(limit=MAX_RESULTS_PER_QUERY + 1)
    assert too_many_results.value.kind is SearchRefusal.INVALID_QUERY
    assert too_many_results.value.code is ErrorCode.INVALID_DOCUMENT

    with pytest.raises(SearchRequestError) as empty:
        SearchRequest(queries=())
    assert empty.value.kind is SearchRefusal.INVALID_QUERY


def test_a_whole_request_issues_one_search_per_query() -> None:
    """A 3x3 request fans out to nine searches and keeps the request's own order."""
    double = endpoints()
    composite = composite_over(double)
    request = build_search_request(
        [
            {"topic": f"Topic {topic}", "text": f"query text {topic} {index}"}
            for topic in range(MAX_TOPICS_PER_RUN)
            for index in range(MAX_QUERIES_PER_TOPIC)
        ]
    )

    outcomes = composite.search_request(request)

    assert [outcome.query for outcome in outcomes] == [entry.text for entry in request.queries]
    assert len(double.requests) == len(request.queries) * len(composite.providers)
    assert all(outcome.results for outcome in outcomes)


def test_a_provider_that_answers_more_than_the_limit_is_truncated_and_counted() -> None:
    """The per-query cap holds, and the hits it removed are counted rather than dropped silently."""
    hits = [
        learn_hit(f"Synthetic page {index}", f"{LEARN_PAGE}-{index}", "Synthetic summary")
        for index in range(MAX_RESULTS_PER_QUERY + 2)
    ]
    double = endpoints(
        learn=fixed(learn_body(*hits)),
        mdn=fixed(mdn_body()),
        wikipedia=fixed(wikipedia_body()),
        stack=fixed(stack_body()),
    )

    outcome = composite_over(double).search(query())

    assert len(outcome.results) == MAX_RESULTS_PER_QUERY
    assert {result.provider for result in outcome.results} == {SearchProviderName.MICROSOFT_LEARN}
    assert outcome.dropped_results == 2
    assert outcome.is_limited


def test_the_merged_result_list_is_capped_at_the_query_limit() -> None:
    """Four providers of one query may overflow the cap; the overflow is counted, not expanded."""
    many = [
        learn_hit(f"Synthetic page {index}", f"{LEARN_PAGE}-{index}", "Synthetic summary")
        for index in range(MAX_RESULTS_PER_QUERY)
    ]
    double = endpoints(
        learn=fixed(learn_body(*many)),
        mdn=fixed(
            mdn_body(
                *[
                    mdn_hit(
                        f"Synthetic MDN page {index}",
                        "Synthetic summary",
                        url=f"{MDN_PAGE}-{index}",
                    )
                    for index in range(MAX_RESULTS_PER_QUERY)
                ]
            )
        ),
        wikipedia=fixed(wikipedia_body()),
        stack=fixed(stack_body()),
    )

    outcome = composite_over(double).search(query())

    assert len(outcome.results) == MAX_RESULTS_PER_QUERY
    # Twenty candidates collapsed to twenty pages and the cap removed ten of them.
    assert outcome.dropped_results == MAX_RESULTS_PER_QUERY
    assert outcome.is_limited


def test_a_repeat_search_inside_the_window_makes_no_new_request() -> None:
    """The cache is keyed by a URL hash, and a repeat search inside the window costs no request."""
    double = endpoints()
    http = http_over(double)
    composite = free_search_provider(http)

    first = composite.search(query())
    requests_after_first = len(double.requests)
    second = composite.search(query())

    assert requests_after_first == len(composite.providers)
    assert len(double.requests) == requests_after_first
    assert second == first
    keys = http.cache.keys()
    assert len(keys) == requests_after_first
    for key in keys:
        assert len(key) == 64
        assert set(key) <= set("0123456789abcdef")
        assert QUERY_TEXT not in key
        assert "asyncio" not in key
    # The key is the digest of the canonical request URL, so a caller can prove it is a URL hash.
    assert keys == tuple(sorted(url_hash(str(request.url)) for request in double.requests))


def test_an_expired_cache_entry_is_fetched_again() -> None:
    """The window is a window: a clock past it re-opens the request."""
    now = [1000.0]
    double = endpoints()
    http = SearchHttp.build(
        transport=httpx.MockTransport(double.handler),
        cache_window_seconds=60.0,
        clock=lambda: now[0],
    )
    composite = free_search_provider(http)

    composite.search(query())
    requests_after_first = len(double.requests)
    now[0] += 61.0
    composite.search(query())

    assert len(double.requests) == requests_after_first * 2


def test_the_cache_window_is_bounded_and_its_ceiling_evicts() -> None:
    """A cache entry is a document, so a bounded cache stays bounded and never stores a failure."""
    cache = UrlHashCache(window_seconds=60.0, max_entries=2, clock=lambda: 0.0)
    cache.put("https://a.example.test/one", {"value": 1})
    cache.put("https://a.example.test/two", {"value": 2})
    cache.put("https://a.example.test/three", {"value": 3})

    assert len(cache) == 2
    assert cache.get("https://a.example.test/one") is None
    assert cache.get("https://a.example.test/three") == {"value": 3}
    with pytest.raises(ValueError):
        cache.key_for("/relative")

    # A failed exchange contributes no document, so it can never be replayed as another answer.
    double = endpoints(learn=fixed({"error": {"message": "Too Many Requests"}}, status=429))
    failing_http = http_over(double)
    free_search_provider(failing_http).search(query())
    assert len(failing_http.cache) == 3


@pytest.mark.parametrize(
    ("reason", "route"),
    [
        (
            SearchLimitReason.RATE_LIMITED,
            fixed({"error": {"message": "Too Many Requests"}}, status=429),
        ),
        (
            SearchLimitReason.QUOTA_EXHAUSTED,
            fixed({"error": {"message": "Forbidden"}}, status=403),
        ),
        (
            SearchLimitReason.UNEXPECTED_STATUS,
            fixed({"error": {"message": "Not Found"}}, status=404),
        ),
    ],
)
def test_a_provider_status_becomes_a_typed_limited_outcome(
    reason: SearchLimitReason, route: Route
) -> None:
    """A 429, a refused account and an unexpected status each keep the other providers' hits."""
    double = endpoints(learn=route)

    outcome = composite_over(double).search(query())

    assert SearchLimit(SearchProviderName.MICROSOFT_LEARN, reason) in outcome.limits
    assert {result.provider for result in outcome.results} == {
        SearchProviderName.MDN,
        SearchProviderName.WIKIPEDIA,
        SearchProviderName.STACK_EXCHANGE,
    }
    assert outcome.is_limited


def test_a_quota_message_in_a_successful_body_is_a_limited_outcome() -> None:
    """A quota refusal carried in a 200 body is read as a quota, never as a result list."""
    double = endpoints(
        wikipedia=fixed(
            {
                "error": {
                    "code": "ratelimited",
                    "info": "You have exceeded your quota of free requests.",
                }
            }
        )
    )

    outcome = composite_over(double).search(query())

    assert SearchLimit(SearchProviderName.WIKIPEDIA, SearchLimitReason.QUOTA_EXHAUSTED) in (
        outcome.limits
    )
    assert all(result.provider is not SearchProviderName.WIKIPEDIA for result in outcome.results)


@pytest.mark.parametrize(
    ("route", "reason"),
    [
        (
            fixed({"results": "not-a-list"}),
            SearchLimitReason.MALFORMED_RESPONSE,
        ),
        (
            raw(b"not json at all"),
            SearchLimitReason.MALFORMED_RESPONSE,
        ),
        (
            fixed({"results": []}, status=200),
            None,
        ),
        (
            raw(b'{"results": []}', media_type="text/html"),
            SearchLimitReason.UNSUPPORTED_CONTENT_TYPE,
        ),
        (
            failing(httpx.ConnectError("synthetic connection refusal")),
            SearchLimitReason.TRANSPORT_FAILED,
        ),
    ],
)
def test_an_unreadable_answer_keeps_valid_hits_and_reports_the_reason(
    route: Route, reason: SearchLimitReason | None
) -> None:
    """A malformed body, a wrong content type and a transport failure are closed reasons."""
    double = endpoints(learn=route)

    outcome = composite_over(double).search(query())

    learn = [
        result
        for result in outcome.results
        if result.provider is SearchProviderName.MICROSOFT_LEARN
    ]
    if reason is None:
        assert learn == []
        assert outcome.limits == ()
    else:
        assert learn == []
        assert SearchLimit(SearchProviderName.MICROSOFT_LEARN, reason) in outcome.limits
    assert len(outcome.results) == 3


def test_one_unreadable_record_is_dropped_and_counted_not_invented() -> None:
    """A hit with a broken locator is removed, and the outcome says a record could not be read."""
    double = endpoints(
        learn=fixed(
            learn_body(
                learn_hit("Synthetic async task", "not-a-locator", "Synthetic summary"),
                learn_hit("Synthetic async task", "javascript:alert(1)", "Synthetic summary"),
                learn_hit("Synthetic async task", LEARN_PAGE, "Synthetic summary"),
            )
        )
    )

    outcome = composite_over(double).search(query())

    learn = [
        result
        for result in outcome.results
        if result.provider is SearchProviderName.MICROSOFT_LEARN
    ]
    assert [result.url for result in learn] == [LEARN_PAGE]
    assert SearchLimit(
        SearchProviderName.MICROSOFT_LEARN, SearchLimitReason.MALFORMED_RESPONSE
    ) in (outcome.limits)
    assert outcome.dropped_results == 2


def test_a_stack_exchange_quota_and_backoff_signal_is_recorded_beside_its_hits() -> None:
    """The API reports quota and backoff on a 200, so the adapter reads both as limit signals."""
    double = endpoints(
        stack=fixed(
            {
                **stack_body(
                    stack_hit("Synthetic async question", STACK_EXCHANGE_PAGE, "<p>Body</p>"),
                    quota_remaining=0,
                ),
                "backoff": 30,
            }
        )
    )

    outcome = composite_over(double).search(query())

    stack = [
        result for result in outcome.results if result.provider is SearchProviderName.STACK_EXCHANGE
    ]
    assert len(stack) == 1
    assert SearchLimit(SearchProviderName.STACK_EXCHANGE, SearchLimitReason.QUOTA_EXHAUSTED) in (
        outcome.limits
    )
    assert SearchLimit(SearchProviderName.STACK_EXCHANGE, SearchLimitReason.RATE_LIMITED) in (
        outcome.limits
    )


def test_the_free_composite_needs_no_key_and_sends_none() -> None:
    """With no credential configured the free family still answers, and no request carries one."""
    double = endpoints()
    provider = build_search_provider("free", transport=httpx.MockTransport(double.handler))

    assert isinstance(provider, FreeSearchComposite)
    outcome = provider.search(query())

    assert outcome.results
    for request in double.requests:
        assert "authorization" not in request.headers
        assert BRAVE_TOKEN_HEADER.lower() not in request.headers


def test_the_brave_adapter_is_built_only_when_a_key_is_configured() -> None:
    """A missing credential is not an error: it means the optional family is not configured."""
    double = endpoints()

    assert build_search_provider("brave", transport=httpx.MockTransport(double.handler)) is None
    assert (
        build_search_provider("brave", api_key="   ", transport=httpx.MockTransport(double.handler))
        is None
    )

    provider = build_search_provider(
        "brave",
        api_key=SYNTHETIC_CREDENTIAL,
        transport=httpx.MockTransport(double.handler),
    )
    assert isinstance(provider, BraveSearchProvider)

    outcome = provider.search(query())
    assert outcome.results
    assert double.count(BRAVE_HOST) == 1
    request = double.requests[0]
    assert str(request.url).startswith(BRAVE_SEARCH_ENDPOINT)
    assert request.headers[BRAVE_TOKEN_HEADER] == SYNTHETIC_CREDENTIAL
    assert request.url.params["count"] == str(MAX_RESULTS_PER_QUERY)


def test_an_unknown_or_single_provider_family_is_refused() -> None:
    """Only the two configured families can be built, so no typo silently selects a provider."""
    with pytest.raises(ValueError) as unknown:
        build_search_provider("duckduckgo")
    assert "free" in str(unknown.value) and "brave" in str(unknown.value)

    with pytest.raises(ValueError):
        build_search_provider("mdn")


def test_the_provider_key_never_reaches_a_log_a_result_or_an_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The credential is a `SecretStr` that only the request header ever reads."""
    double = endpoints(brave=fixed({"error": {"detail": "Forbidden"}}, status=403))
    provider = BraveSearchProvider(http_over(double), api_key=SYNTHETIC_CREDENTIAL)

    with caplog.at_level(logging.DEBUG):
        outcome = provider.search(query())
    with pytest.raises(ValueError) as blank:
        BraveSearchProvider(http_over(endpoints()), api_key="")

    assert SYNTHETIC_CREDENTIAL not in repr(provider)
    assert SYNTHETIC_CREDENTIAL not in repr(outcome)
    assert SYNTHETIC_CREDENTIAL not in caplog.text
    assert SYNTHETIC_CREDENTIAL not in str(blank.value)
    assert outcome.limits == (
        SearchLimit(SearchProviderName.BRAVE, SearchLimitReason.QUOTA_EXHAUSTED),
    )


def test_a_query_carrying_a_private_field_is_refused_without_echoing_it() -> None:
    """The field allowlist is the privacy boundary: an unknown field is refused whole."""
    with pytest.raises(SearchRequestError) as refused:
        build_public_search_query(
            {"topic": TOPIC, "text": QUERY_TEXT, "cv": LEAK_MARKER, "employer": LEAK_MARKER}
        )

    assert refused.value.kind is SearchRefusal.PRIVATE_FIELD
    assert refused.value.code is ErrorCode.POLICY_REJECTED
    assert LEAK_MARKER not in str(refused.value)
    assert LEAK_MARKER not in repr(refused.value.details)

    with pytest.raises(TypeError):
        PublicSearchQuery(topic=TOPIC, text=QUERY_TEXT, candidate=LEAK_MARKER)  # type: ignore[call-arg]


def test_the_query_type_has_no_private_field_at_all() -> None:
    """The request shape has nowhere to put a candidate, a CV, an employer, a note or an answer."""
    names = {field.name for field in dataclasses.fields(PublicSearchQuery)}

    assert names == PUBLIC_QUERY_FIELDS
    assert names.isdisjoint(PRIVATE_FIELD_NAMES)
    assert query().policy_version == SEARCH_POLICY_VERSION


@pytest.mark.parametrize(
    "text",
    [
        "python\ncandidate: synthetic person",
        "python\tasyncio",
        "x" * 121,
    ],
)
def test_a_query_shaped_like_private_content_is_refused(text: str) -> None:
    """A public phrase is one printable line; a pasted CV paragraph is not."""
    with pytest.raises(SearchRequestError) as refused:
        query(text=text)

    assert refused.value.kind is SearchRefusal.PRIVATE_FIELD


def test_refusal_codes_are_the_documented_d06_codes() -> None:
    """Every refusal kind maps to one D-06 code, so the API needs no second vocabulary."""
    assert set(REFUSAL_CODES) == set(SearchRefusal)
    assert REFUSAL_CODES[SearchRefusal.PRIVATE_FIELD] is ErrorCode.POLICY_REJECTED
    assert REFUSAL_CODES[SearchRefusal.INVALID_QUERY] is ErrorCode.INVALID_DOCUMENT
    assert REFUSAL_CODES[SearchRefusal.BUDGET_EXHAUSTED] is ErrorCode.BUDGET_EXCEEDED


def test_the_composite_refuses_an_empty_foreign_or_duplicated_family() -> None:
    """A composite is configured from free adapters once, not from anything a caller supplies."""
    http = http_over(endpoints())
    learn, mdn, _wikipedia, _stack = free_providers(http)

    with pytest.raises(ValueError):
        FreeSearchComposite(())
    with pytest.raises(ValueError):
        FreeSearchComposite((BraveSearchProvider(http, api_key=SYNTHETIC_CREDENTIAL),))
    with pytest.raises(ValueError):
        FreeSearchComposite((learn, learn))
    with pytest.raises(ValueError):
        FreeSearchComposite((object(),))
    assert len(FreeSearchComposite((learn, mdn)).providers) == 2


def test_an_outcome_refuses_an_order_or_a_locator_the_contract_forbids() -> None:
    """The outcome and the hit prove their invariants, so an adapter cannot return a sloppy one."""
    first = SearchResult(
        provider=SearchProviderName.MICROSOFT_LEARN,
        query=QUERY_TEXT,
        rank=1,
        title="Synthetic documentation",
        url=LEARN_PAGE,
        snippet="Synthetic summary",
        authority=SourceAuthority.PRIMARY,
    )
    second = SearchResult(
        provider=SearchProviderName.WIKIPEDIA,
        query=QUERY_TEXT,
        rank=1,
        title="Synthetic article",
        url="https://en.wikipedia.org/wiki/Synthetic",
        snippet="Synthetic summary",
        authority=SourceAuthority.SECONDARY,
    )

    with pytest.raises(ValueError):
        SearchOutcome(query=QUERY_TEXT, results=(second, first))
    with pytest.raises(ValueError):
        SearchOutcome(query=QUERY_TEXT, results=(first, first))
    with pytest.raises(ValueError):
        SearchOutcome(
            query=QUERY_TEXT,
            results=(first,),
            limits=(SearchLimit(SearchProviderName.MDN, SearchLimitReason.RATE_LIMITED),) * 2,
        )
    with pytest.raises(ValueError):
        dataclasses.replace(first, url=f"{LEARN_PAGE}/")
    with pytest.raises(ValueError):
        dataclasses.replace(first, provider=SearchProviderName.FREE_COMPOSITE)
    with pytest.raises(ValueError):
        dataclasses.replace(first, rank=MAX_RESULTS_PER_QUERY + 1)
    with pytest.raises(ValueError):
        SearchOutcome(query=QUERY_TEXT, results=(), dropped_results=-1)


def test_a_duplicate_is_not_reported_when_the_cap_removed_its_survivor() -> None:
    """A cap that removes the surviving copy also removes the duplicate record naming it."""
    limit = 5
    learn_pages = [f"{LEARN_PAGE}-{index}" for index in range(limit)]
    mdn_pages = [f"{MDN_PAGE}-{index}" for index in range(limit)]
    double = endpoints(
        learn=fixed(
            learn_body(
                *[
                    learn_hit(f"Synthetic page {index}", page, "Synthetic summary")
                    for index, page in enumerate(learn_pages)
                ]
            )
        ),
        mdn=fixed(
            mdn_body(
                *[
                    mdn_hit(f"Synthetic MDN page {index}", "Synthetic summary", url=page)
                    for index, page in enumerate(mdn_pages)
                ]
            )
        ),
        # Stack Exchange repeats every MDN page, so each survivor is an MDN hit.
        stack=fixed(
            stack_body(
                *[
                    stack_hit(f"Synthetic question {index}", page, "<p>Body</p>")
                    for index, page in enumerate(mdn_pages)
                ]
            )
        ),
        wikipedia=fixed(wikipedia_body()),
    )

    capped = composite_over(double).search(query(limit=limit))
    full = composite_over(double).search(query())

    assert len(capped.results) == limit
    assert {result.provider for result in capped.results} == {SearchProviderName.MICROSOFT_LEARN}
    assert capped.duplicates == ()
    # The same double without the cap reports all five MDN survivors, so the empty tuple above is
    # the cap's effect rather than a missing duplicate.
    assert len(full.duplicates) == limit
    assert {duplicate.kept for duplicate in full.duplicates} == {SearchProviderName.MDN}
    surviving = {result.url for result in full.results}
    assert all(duplicate.canonical_url in surviving for duplicate in full.duplicates)


def test_adapter_timeout_defaults_are_pinned_to_the_server_settings() -> None:
    """The adapter default and the setting cannot drift into two different numbers."""
    assert DEFAULT_TIMEOUT_SECONDS == DEFAULT_SEARCH_TIMEOUT_SECONDS
    assert MAX_TIMEOUT_SECONDS == MAX_SEARCH_TIMEOUT_SECONDS
    assert DEFAULT_CACHE_WINDOW_SECONDS > 0
    with pytest.raises(ValueError):
        SearchHttp.build(timeout_seconds=0)
    with pytest.raises(ValueError):
        SearchHttp.build(timeout_seconds=MAX_TIMEOUT_SECONDS + 1)


def test_the_search_adapters_open_no_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    """A full composite search succeeds with socket construction and name lookup impossible."""

    def _fail(*_args: object, **_kwargs: object) -> object:
        """Refuse any attempt to build a socket or resolve a name."""
        raise AssertionError("the search adapters must not touch the network")

    monkeypatch.setattr(socket, "socket", _fail)
    monkeypatch.setattr(socket, "create_connection", _fail)
    monkeypatch.setattr(socket, "getaddrinfo", _fail)

    outcome = composite_over(endpoints()).search(query())

    assert len(outcome.results) == 4
    assert outcome.limits == ()
