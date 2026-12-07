"""Offline tests for the search rights registry, its quota numbers and the rights gate.

D-24 makes search rights-first and CP15 records an incomplete per-provider rights registry as
limitation L28, so the registry's job is narrow: say, per provider, what the reviewed rights
position is, what attribution a rendered hit must carry, what free-tier bound the adapter respects
and how long one document may be replayed. This module proves the properties the card names, without
a network: every request is answered by an `httpx.MockTransport` double, so the suite's autouse
network guard stays enabled.

What is covered, and why each case exists:

* every selectable provider has a row, and a provider with no row is refused rather than defaulted
  to `reviewed`;
* a `refused` provider cannot be composed into a family, and the refusal names the provider and the
  status only;
* the review state and the attribution are the closed vocabularies, and `pending_review` stays
  visible on the row a caller reads;
* the table is immutable, names no credential and holds no URL or pasted legal text;
* the quota and refresh numbers are positive, inside the reviewed budget, and pinned to the port and
  the server settings they mirror;
* a 429 and a quota envelope still produce a `limited` outcome with the documented reason, and no
  second provider is called in place of the one that refused.

Every fixture is synthetic: the hosts are the providers' real endpoints because the request shape is
what a test checks, while titles, snippets, page paths and the credential are invented strings.
"""

from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Final

import httpx
import pytest

from roleward.adapters.search import (
    BraveSearchProvider,
    FreeSearchComposite,
    SearchHttp,
    build_search_provider,
    free_providers,
)
from roleward.adapters.search.providers import (
    BRAVE_SEARCH_ENDPOINT,
    BRAVE_TOKEN_HEADER,
    LEARN_SEARCH_ENDPOINT,
    MDN_SEARCH_ENDPOINT,
    STACK_EXCHANGE_SEARCH_ENDPOINT,
    WIKIPEDIA_API_ENDPOINT,
)
from roleward.adapters.search.rights import (
    PROVIDER_RIGHTS,
    REVIEWED_QUERIES_PER_RUN,
    REVIEWED_RESULTS_PER_QUERY,
    SearchAttribution,
    SearchProviderRights,
    SearchQuota,
    SearchRightsRefusal,
    SearchRightsRefusalKind,
    SearchRightsStatus,
    composable_providers,
    provider_rights,
    require_composable_rights,
)
from roleward.api.settings import (
    DEFAULT_SEARCH_MAX_QUERIES_PER_RUN,
    DEFAULT_SEARCH_MAX_RESULTS_PER_QUERY,
)
from roleward.engine.ports.search import (
    MAX_RESULTS_PER_QUERY,
    SOURCE_PROVIDERS,
    PublicSearchQuery,
    SearchLimit,
    SearchLimitReason,
    SearchOutcome,
    SearchProviderName,
)

#: Hosts of the five allowlisted endpoints, which is what the double routes on.
LEARN_HOST: Final[str] = "learn.microsoft.com"
MDN_HOST: Final[str] = "developer.mozilla.org"
WIKIPEDIA_HOST: Final[str] = "en.wikipedia.org"
STACK_EXCHANGE_HOST: Final[str] = "api.stackexchange.com"
BRAVE_HOST: Final[str] = "api.search.brave.com"

#: One synthetic public query and topic label, reused where a single search is enough.
QUERY_TEXT: Final[str] = "python asyncio task cancellation"
TOPIC: Final[str] = "Python async tasks"

#: A synthetic credential planted so a test can prove the registry names no secret.
SYNTHETIC_CREDENTIAL: Final[str] = "synthetic-brave-token-not-a-real-key"

#: Synthetic page locators, one per provider. None is a real page.
LEARN_PAGE: Final[str] = "https://learn.microsoft.com/en-us/dotnet/api/synthetic-async-task"
MDN_PAGE: Final[str] = "https://developer.mozilla.org/en-US/docs/Web/API/SyntheticPromise"
WIKIPEDIA_TITLE: Final[str] = "Synthetic asynchronous input/output"
STACK_EXCHANGE_PAGE: Final[str] = "https://stackoverflow.com/questions/1000001/synthetic-async"
BRAVE_PAGE: Final[str] = "https://synthetic-search.example.test/async-guide"

#: Fields of one rights row, so a test can prove no field was added silently.
RIGHTS_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "provider",
        "display_name",
        "status",
        "rights_statement",
        "licence",
        "attribution",
        "quota",
        "refresh_seconds",
    }
)

#: Shape of a URL, which a rights row must never carry: the statement is a name, not a link.
URL_PATTERN: Final[re.Pattern[str]] = re.compile(r"[a-z][a-z0-9+.-]*://", re.IGNORECASE)


def query(*, text: str = QUERY_TEXT) -> PublicSearchQuery:
    """Build one public query with the synthetic defaults.

    Args:
        text: Query text.

    Returns:
        The validated query.
    """
    return PublicSearchQuery(topic=TOPIC, text=text)


def json_response(payload: Mapping[str, object], *, status: int = 200) -> httpx.Response:
    """Build one synthetic JSON response.

    Args:
        payload: Document body.
        status: HTTP status code.

    Returns:
        The response the double hands back.
    """
    return httpx.Response(
        status,
        headers={"content-type": "application/json; charset=utf-8"},
        content=json.dumps(payload).encode("utf-8"),
    )


def fixed(payload: Mapping[str, object], *, status: int = 200) -> Route:
    """Build a route that always answers one document.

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


#: One route of the synthetic endpoint double.
type Route = Callable[[httpx.Request], httpx.Response]


class RecordingEndpoints:
    """Synthetic provider endpoints that record every request and answer from a route table.

    An unrouted host raises, so a request to a host the test did not configure fails loudly instead
    of silently becoming an extra call nobody counted.
    """

    def __init__(self, routes: Mapping[str, Route]) -> None:
        """Bind one route per host.

        Args:
            routes: Host name to the answer that host gives.
        """
        self._routes = dict(routes)
        self._requests: list[httpx.Request] = []

    @property
    def requests(self) -> tuple[httpx.Request, ...]:
        """Return every request the double answered, in order.

        Returns:
            The recorded requests, so a test can assert a host count or a header.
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
            AssertionError: If no route is registered for the request's host.
        """
        route = self._routes.get(request.url.host)
        if route is None:
            raise AssertionError(f"no synthetic route for host {request.url.host}")
        self._requests.append(request)
        return route(request)


def free_routes() -> dict[str, Route]:
    """Build one route per free provider host, each answering one synthetic hit.

    Returns:
        The route table of the four keyless providers.
    """
    return {
        LEARN_HOST: fixed(
            {
                "results": [
                    {
                        "title": "Synthetic async task",
                        "url": LEARN_PAGE,
                        "description": "Synthetic summary",
                    }
                ]
            }
        ),
        MDN_HOST: fixed(
            {
                "documents": [
                    {"title": "Synthetic promise", "url": MDN_PAGE, "summary": "Synthetic summary"}
                ]
            }
        ),
        WIKIPEDIA_HOST: fixed(
            {"query": {"search": [{"title": WIKIPEDIA_TITLE, "snippet": "Synthetic snippet."}]}}
        ),
        STACK_EXCHANGE_HOST: fixed(
            {
                "items": [
                    {"title": "Synthetic async question", "link": STACK_EXCHANGE_PAGE, "body": "B"}
                ],
                "quota_remaining": 250,
            }
        ),
    }


def http_over(endpoints: RecordingEndpoints) -> SearchHttp:
    """Build one search transport over the double's mocked transport.

    Args:
        endpoints: Synthetic provider endpoints.

    Returns:
        A transport that contacts only the double.
    """
    return SearchHttp.build(transport=httpx.MockTransport(endpoints.handler))


def overlay(
    provider: SearchProviderName,
    *,
    status: SearchRightsStatus,
    registry: Mapping[SearchProviderName, SearchProviderRights],
) -> Mapping[SearchProviderName, SearchProviderRights]:
    """Return a copy of one registry with one provider's status replaced.

    Args:
        provider: Provider whose status the test changes.
        status: Replacement review state.
        registry: Table to copy.

    Returns:
        A new read-only table with exactly one row replaced, so the reviewed constant stays intact.
    """
    updated = dict(registry)
    updated[provider] = dataclasses.replace(updated[provider], status=status)
    return MappingProxyType(updated)


def test_every_selectable_provider_has_one_reviewed_rights_row() -> None:
    """Each provider a family can select is registered, and nothing else is."""
    assert set(PROVIDER_RIGHTS) == {provider for provider in SOURCE_PROVIDERS}
    assert set(PROVIDER_RIGHTS) == {
        SearchProviderName.MICROSOFT_LEARN,
        SearchProviderName.MDN,
        SearchProviderName.WIKIPEDIA,
        SearchProviderName.STACK_EXCHANGE,
        SearchProviderName.BRAVE,
    }
    # The composite is a family, not a source: it has no rights of its own to record.
    assert SearchProviderName.FREE_COMPOSITE not in PROVIDER_RIGHTS
    for provider, row in PROVIDER_RIGHTS.items():
        assert row.provider is provider
        assert frozenset(field.name for field in dataclasses.fields(row)) == RIGHTS_FIELDS


def test_a_provider_with_no_row_is_refused_rather_than_defaulted_to_reviewed() -> None:
    """A lookup for an unregistered provider is a refusal, never a permissive default."""
    with pytest.raises(SearchRightsRefusal) as missing:
        provider_rights(SearchProviderName.FREE_COMPOSITE)

    assert missing.value.kind is SearchRightsRefusalKind.UNKNOWN_PROVIDER
    assert missing.value.status is None
    assert missing.value.provider is SearchProviderName.FREE_COMPOSITE
    assert "free" in str(missing.value)

    # The same refusal through the composition gate, so an unknown provider cannot be queried by
    # going through the other entry point.
    with pytest.raises(SearchRightsRefusal) as gate:
        require_composable_rights(SearchProviderName.FREE_COMPOSITE)
    assert gate.value.kind is SearchRightsRefusalKind.UNKNOWN_PROVIDER


def test_the_registry_statuses_and_attributions_are_the_closed_vocabulary() -> None:
    """Every row carries a member of each closed enum, and nothing invented a fourth value."""
    assert {status.value for status in SearchRightsStatus} == {
        "reviewed",
        "pending_review",
        "refused",
    }
    assert {attribution.value for attribution in SearchAttribution} == {
        "none",
        "provider_name",
        "provider_link",
    }
    for row in PROVIDER_RIGHTS.values():
        assert type(row.status) is SearchRightsStatus
        assert type(row.attribution) is SearchAttribution
        assert row.rights_statement.strip() == row.rights_statement
        assert row.display_name.strip()


def test_an_unreviewed_provider_is_visible_as_pending_rather_than_silently_allowed() -> None:
    """No row claims `reviewed`: the corpus visibility applies to a provider's rights too."""
    assert {row.status for row in PROVIDER_RIGHTS.values()} == {SearchRightsStatus.PENDING_REVIEW}
    for row in PROVIDER_RIGHTS.values():
        assert row.is_reviewed is False
        assert row.is_refused is False
        # The pending statement is readable, so a run record can surface it.
        assert row.rights_statement
        assert provider_rights(row.provider, registry=PROVIDER_RIGHTS) is row


def test_a_refused_provider_cannot_be_composed_into_a_family() -> None:
    """`refused` stops composition, and the message names the provider and the status only."""
    refused = overlay(
        SearchProviderName.WIKIPEDIA, status=SearchRightsStatus.REFUSED, registry=PROVIDER_RIGHTS
    )

    with pytest.raises(SearchRightsRefusal) as refusal:
        require_composable_rights(SearchProviderName.WIKIPEDIA, registry=refused)

    assert refusal.value.kind is SearchRightsRefusalKind.RIGHTS_REFUSED
    assert refusal.value.status is SearchRightsStatus.REFUSED
    message = str(refusal.value)
    assert "wikipedia" in message
    assert "refused" in message
    # Nothing beyond the provider and the status: no licence text, no URL, no row content.
    assert "%" not in message
    assert "http" not in message
    assert "cc-by" not in message

    endpoints = RecordingEndpoints(free_routes())
    with pytest.raises(SearchRightsRefusal):
        FreeSearchComposite(free_providers(http_over(endpoints)), registry=refused)
    # A refused provider is refused before it is asked anything.
    assert endpoints.requests == ()

    # Composable providers exclude it, so a caller can show the reviewed position up front.
    assert SearchProviderName.WIKIPEDIA not in composable_providers(registry=refused)
    assert composable_providers() == SOURCE_PROVIDERS


def test_a_reviewed_provider_passes_the_composition_gate() -> None:
    """A row is composable when it is present, and `reviewed` is not required to compose."""
    reviewed = overlay(
        SearchProviderName.MDN, status=SearchRightsStatus.REVIEWED, registry=PROVIDER_RIGHTS
    )

    row = require_composable_rights(SearchProviderName.MDN, registry=reviewed)

    assert row.status is SearchRightsStatus.REVIEWED
    assert row.is_reviewed is True
    endpoints = RecordingEndpoints(free_routes())
    composite = FreeSearchComposite(free_providers(http_over(endpoints)), registry=reviewed)
    assert SearchProviderName.MDN in composite.providers


def test_a_provider_with_no_row_cannot_be_composed_either() -> None:
    """Composition refuses a provider the registry does not describe."""
    reviewed = MappingProxyType(
        {
            provider: row
            for provider, row in PROVIDER_RIGHTS.items()
            if provider is not SearchProviderName.STACK_EXCHANGE
        }
    )
    endpoints = RecordingEndpoints(free_routes())

    with pytest.raises(SearchRightsRefusal) as refusal:
        FreeSearchComposite(free_providers(http_over(endpoints)), registry=reviewed)

    assert refusal.value.kind is SearchRightsRefusalKind.UNKNOWN_PROVIDER
    assert "stack_exchange" in str(refusal.value)
    assert endpoints.requests == ()


def test_the_table_is_immutable_and_names_no_credential_or_url() -> None:
    """The reviewed table is a constant: read-only, secret-free and free of pasted legal text."""
    with pytest.raises(TypeError):
        PROVIDER_RIGHTS[SearchProviderName.MDN] = PROVIDER_RIGHTS[SearchProviderName.BRAVE]  # type: ignore[index]
    with pytest.raises(TypeError):
        MappingProxyType(PROVIDER_RIGHTS)[SearchProviderName.MDN] = (  # type: ignore[index]
            PROVIDER_RIGHTS[SearchProviderName.BRAVE]
        )
    assert isinstance(PROVIDER_RIGHTS, MappingProxyType)
    with pytest.raises(dataclasses.FrozenInstanceError):
        PROVIDER_RIGHTS[SearchProviderName.MDN].status = SearchRightsStatus.REVIEWED  # type: ignore[misc]

    rendered = "\n".join(
        f"{row.provider.value} {row.display_name} {row.rights_statement} {row.licence} "
        f"{row.attribution.value} {row.quota.requests_per_run} {row.quota.results_per_query} "
        f"{row.refresh_seconds}"
        for row in PROVIDER_RIGHTS.values()
    )
    assert SYNTHETIC_CREDENTIAL not in rendered
    assert BRAVE_TOKEN_HEADER.lower() not in rendered.lower()
    assert "api_key" not in rendered.casefold()
    assert "token" not in rendered.casefold()
    # A statement is a name, never a link, and a licence is an identifier or the explicit absence.
    assert URL_PATTERN.search(rendered) is None
    for row in PROVIDER_RIGHTS.values():
        assert len(row.rights_statement) <= 64
        assert URL_PATTERN.search(row.rights_statement) is None
        if row.licence is not None:
            assert URL_PATTERN.search(row.licence) is None
            assert len(row.licence) <= 32


def test_the_quota_and_refresh_numbers_are_positive_and_inside_the_reviewed_budget() -> None:
    """A quota cannot exceed what D-24 reviewed, and the numbers mirror the server settings."""
    assert REVIEWED_QUERIES_PER_RUN == DEFAULT_SEARCH_MAX_QUERIES_PER_RUN
    assert REVIEWED_RESULTS_PER_QUERY == DEFAULT_SEARCH_MAX_RESULTS_PER_QUERY
    assert REVIEWED_RESULTS_PER_QUERY == MAX_RESULTS_PER_QUERY
    for row in PROVIDER_RIGHTS.values():
        assert type(row.quota) is SearchQuota
        assert 1 <= row.quota.requests_per_run <= REVIEWED_QUERIES_PER_RUN
        assert 1 <= row.quota.results_per_query <= REVIEWED_RESULTS_PER_QUERY
        assert row.quota.requests_per_run > 0
        assert row.quota.results_per_query > 0
        assert row.refresh_seconds > 0
        assert row.refresh_seconds == PROVIDER_RIGHTS[row.provider].refresh_seconds


@pytest.mark.parametrize(
    ("requests_per_run", "results_per_query"),
    [
        (0, 1),
        (1, 0),
        (-1, 5),
        (5, -1),
        (REVIEWED_QUERIES_PER_RUN + 1, 1),
        (1, MAX_RESULTS_PER_QUERY + 1),
    ],
)
def test_a_quota_outside_the_reviewed_budget_is_refused(
    requests_per_run: int, results_per_query: int
) -> None:
    """A table row cannot promise more than the reviewed request budget allows."""
    with pytest.raises(ValueError):
        SearchQuota(requests_per_run=requests_per_run, results_per_query=results_per_query)


def test_a_row_refuses_a_blank_statement_a_non_positive_window_or_a_family_provider() -> None:
    """A malformed row is a table defect rather than a permissive default."""
    base = PROVIDER_RIGHTS[SearchProviderName.MDN]
    with pytest.raises(ValueError):
        dataclasses.replace(base, rights_statement=" ")
    with pytest.raises(ValueError):
        dataclasses.replace(base, display_name="")
    with pytest.raises(ValueError):
        dataclasses.replace(base, licence="   ")
    with pytest.raises(ValueError):
        dataclasses.replace(base, refresh_seconds=0.0)
    with pytest.raises(ValueError):
        dataclasses.replace(base, provider=SearchProviderName.FREE_COMPOSITE)
    with pytest.raises(ValueError):
        dataclasses.replace(base, status="approved")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        dataclasses.replace(base, attribution="provider")  # type: ignore[arg-type]


def test_the_attribution_label_is_the_provider_name_or_nothing() -> None:
    """A renderer branches on the closed value, so `none` never prints as a credit."""
    for row in PROVIDER_RIGHTS.values():
        if row.attribution is SearchAttribution.NONE:
            assert row.attribution_label() == ""
        else:
            assert row.attribution_label() == row.display_name


def test_a_429_is_a_limited_outcome_and_no_other_provider_is_called() -> None:
    """A rate limit degrades to the closed reason beside the other providers' hits."""
    routes = free_routes()
    routes[LEARN_HOST] = fixed({"error": {"message": "Too many requests"}}, status=429)
    endpoints = RecordingEndpoints(routes)

    outcome = FreeSearchComposite(free_providers(http_over(endpoints))).search(query())

    assert (
        SearchLimit(SearchProviderName.MICROSOFT_LEARN, SearchLimitReason.RATE_LIMITED)
        in outcome.limits
    )
    assert outcome.is_limited
    # The three answering providers still contribute, and nothing is invented to fill the gap.
    assert {result.provider for result in outcome.results} == {
        SearchProviderName.MDN,
        SearchProviderName.WIKIPEDIA,
        SearchProviderName.STACK_EXCHANGE,
    }
    # No provider is asked twice, and the refused one is never retried against a paid alternative.
    for host in (LEARN_HOST, MDN_HOST, WIKIPEDIA_HOST, STACK_EXCHANGE_HOST):
        assert endpoints.count(host) == 1
    assert endpoints.count(BRAVE_HOST) == 0


def test_a_quota_envelope_is_a_limited_outcome_with_its_documented_reason() -> None:
    """An exhausted allowance is `QUOTA_EXHAUSTED`, not a paid fallback and not a hit."""
    routes = free_routes()
    routes[MDN_HOST] = fixed({"error": {"detail": "You have exceeded your API quota"}})
    endpoints = RecordingEndpoints(routes)

    outcome = FreeSearchComposite(free_providers(http_over(endpoints))).search(query())

    assert SearchLimit(SearchProviderName.MDN, SearchLimitReason.QUOTA_EXHAUSTED) in outcome.limits
    assert outcome.is_limited
    assert SearchProviderName.MDN not in {result.provider for result in outcome.results}
    assert endpoints.count(MDN_HOST) == 1
    assert endpoints.count(BRAVE_HOST) == 0


def test_a_keyed_family_without_a_credential_is_none_rather_than_a_paid_fallback() -> None:
    """The optional family reports itself unconfigured; nothing else is substituted for it."""
    endpoints = RecordingEndpoints({BRAVE_HOST: fixed({"web": {"results": []}})})
    transport = httpx.MockTransport(endpoints.handler)

    assert build_search_provider("brave", transport=transport) is None
    assert build_search_provider("brave", api_key="   ", transport=transport) is None
    assert endpoints.requests == ()


def test_a_brave_quota_refusal_carries_the_credential_in_no_limit_or_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A refused keyed provider is still a typed limit, and the credential stays in the header."""
    endpoints = RecordingEndpoints(
        {BRAVE_HOST: fixed({"error": {"detail": "Forbidden"}}, status=403)}
    )
    adapter = BraveSearchProvider(http_over(endpoints), api_key=SYNTHETIC_CREDENTIAL)

    outcome = adapter.search(query())

    assert outcome.limits == (
        SearchLimit(SearchProviderName.BRAVE, SearchLimitReason.QUOTA_EXHAUSTED),
    )
    assert outcome.results == ()
    assert SYNTHETIC_CREDENTIAL not in repr(outcome)
    assert SYNTHETIC_CREDENTIAL not in caplog.text
    assert endpoints.requests[0].headers[BRAVE_TOKEN_HEADER] == SYNTHETIC_CREDENTIAL


def test_the_endpoints_the_rows_describe_are_the_ones_the_adapters_call() -> None:
    """The registry is data about providers the adapters really use, not a parallel list."""
    called: list[str] = []
    for endpoint in (
        LEARN_SEARCH_ENDPOINT,
        MDN_SEARCH_ENDPOINT,
        WIKIPEDIA_API_ENDPOINT,
        STACK_EXCHANGE_SEARCH_ENDPOINT,
        BRAVE_SEARCH_ENDPOINT,
    ):
        host = httpx.URL(endpoint).host
        called.append(host)
    assert {host for host in called} == {
        LEARN_HOST,
        MDN_HOST,
        WIKIPEDIA_HOST,
        STACK_EXCHANGE_HOST,
        BRAVE_HOST,
    }
    assert len(called) == len(PROVIDER_RIGHTS)


def test_an_outcome_carries_only_the_registered_providers() -> None:
    """A limit names a registered provider, so a rights row always exists for what a run reports."""
    routes = free_routes()
    routes[STACK_EXCHANGE_HOST] = fixed({"items": []}, status=500)
    endpoints = RecordingEndpoints(routes)

    outcome: SearchOutcome = FreeSearchComposite(free_providers(http_over(endpoints))).search(
        query()
    )

    assert outcome.limits == (
        SearchLimit(SearchProviderName.STACK_EXCHANGE, SearchLimitReason.UNEXPECTED_STATUS),
    )
    for limit in outcome.limits:
        assert provider_rights(limit.provider).provider is limit.provider
