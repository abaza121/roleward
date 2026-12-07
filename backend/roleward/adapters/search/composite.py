"""The free search composite and the one place a search family is built from configuration.

Plan section 7.6 describes the seam as "`SearchProvider.search` fans out to the configured
providers", and D-23 makes the default a keyless composite of Microsoft Learn, MDN, Wikipedia and
Stack Exchange. `FreeSearchComposite` is that fan-out: it asks every free adapter for one query,
merges the answers into one deduplicated list and reports every loss. `build_search_provider` is the
only function that turns a configured family name into an adapter, so composition has one place to
call and the credential rule lives in one place instead of in a route.

Merging rules
-------------
The composite does three things to the hits its providers returned and nothing else.

* **One page appears once.** `roleward.engine.ports.search.dedupe_results` keeps the most
  authoritative copy in `result_order_key` order and names the dropped providers, so a Wikipedia
  article that also appears in a free-doc query is one result whose surviving provider is the
  official page.
* **The per-query cap holds.** At most the query's own limit survives, and every hit removed by that
  cap is counted in `dropped_results`; a provider that answered more than it was asked for is
  truncated and says so (D-24 "10 results/query").
* **Every provider's loss is kept.** A rate limit or a malformed body from one provider sits beside
  the results the others returned, and the outcome is `is_limited` without being empty, which is
  exactly the `limited` pack plan section 7.6 requires instead of a paid fallback.

A duplicate whose survivor was itself removed by the cap is not reported, because the outcome
already says the page is absent: naming a survivor the caller cannot see would be worse than silent.

Rights gate
-----------
`roleward.adapters.search.rights` states each provider's reviewed rights position, and this module
is where that table is read: `require_composable_rights` is the one call that consults it, so a
provider with no row and a provider whose review refused this use are both stopped here instead of
being queried and described afterwards. A `pending_review` row passes, because an open review is not
a refusal; it stays visible on the row a caller can read. Neither the composite nor the builder
keeps a second copy of that table, so "which providers may be composed" has one answer.

Keyless by construction
-----------------------
`free_search_provider` builds the four free adapters over one shared `SearchHttp` and needs no
credential at all. The Brave adapter is constructed only by `build_search_provider` when a family
name of `brave` *and* a non-empty credential are both supplied; a missing credential returns `None`
rather than raising, because an optional provider that is not configured is not an error (D-23).
Nothing here reads the environment: a composition root passes the settings values in, so the
credential never becomes module state that a log line or a traceback could render.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Final

import httpx
from pydantic import SecretStr

from roleward.adapters.search.cache import DEFAULT_CACHE_WINDOW_SECONDS
from roleward.adapters.search.http import DEFAULT_TIMEOUT_SECONDS, SearchHttp
from roleward.adapters.search.providers import BraveSearchProvider, free_providers
from roleward.adapters.search.rights import (
    PROVIDER_RIGHTS,
    SearchProviderRights,
    require_composable_rights,
)
from roleward.engine.ports.search import (
    FREE_PROVIDER_ORDER,
    PublicSearchQuery,
    SearchLimit,
    SearchLimitReason,
    SearchOutcome,
    SearchProvider,
    SearchProviderName,
    SearchRequest,
    SearchResult,
    dedupe_results,
)

#: Families a configuration root may select: the keyless free composite and the optional Brave one.
CONFIGURABLE_FAMILIES: Final[tuple[SearchProviderName, ...]] = (
    SearchProviderName.FREE_COMPOSITE,
    SearchProviderName.BRAVE,
)


class FreeSearchComposite:
    """One query fanned out to the allowlisted free providers, merged into one capped outcome.

    The composite is itself a `SearchProvider`, so the runtime calls it exactly as it would call a
    single adapter. It relays hits and never claims them: every result keeps the concrete provider
    that found it, and its own name only ever appears as the family, never on a hit.
    """

    def __init__(
        self,
        providers: Sequence[object],
        *,
        registry: Mapping[SearchProviderName, SearchProviderRights] = PROVIDER_RIGHTS,
    ) -> None:
        """Bind the free providers, ordered by the composite's documented priority.

        Args:
            providers: A non-empty subset of `FREE_PROVIDER_ORDER`; a test may supply a double in
                place of one adapter, and a run may narrow the family by leaving one out. The
                argument is read as arbitrary objects so the constructor proves each one is a
                `SearchProvider` rather than trusting the caller's annotation.
            registry: Reviewed rights table to consult; the reviewed constant unless a deployment
                or a test supplies its own overlay. It is read here and nowhere else in this module,
                so the composition path has one place that decides whether a provider is usable.

        Raises:
            ValueError: If the sequence is empty, holds anything that is not a `SearchProvider`, or
                holds a provider outside the free family, twice. Each case is a configuration defect
                rather than a learner outcome.
            SearchRightsRefusal: With kind `UNKNOWN_PROVIDER` when the registry holds no rights row
                for a provider, and kind `RIGHTS_REFUSED` when review refused it; the message names
                the provider and its status only. It is a `ValueError`, so a caller that already
                refuses an uncomposable family keeps one catch point.
        """
        if not providers:
            raise ValueError("the free composite needs at least one free provider")
        seen: set[SearchProviderName] = set()
        ordered: list[SearchProvider] = []
        for provider in providers:
            if not isinstance(provider, SearchProvider):
                raise ValueError("the free composite reads SearchProvider implementations only")
            if provider.name not in FREE_PROVIDER_ORDER:
                raise ValueError(
                    f"{provider.name.value} is not a free provider; the composite fans out over "
                    "Microsoft Learn, MDN, Wikipedia and Stack Exchange only"
                )
            if provider.name in seen:
                raise ValueError(f"{provider.name.value} is configured twice in one composite")
            # Rights before inclusion: a provider nobody reviewed, or one review refused, never
            # becomes part of a family merely because it is free to call.
            require_composable_rights(provider.name, registry=registry)
            seen.add(provider.name)
            ordered.append(provider)
        self._providers = tuple(
            sorted(ordered, key=lambda provider: FREE_PROVIDER_ORDER.index(provider.name))
        )

    @property
    def name(self) -> SearchProviderName:
        """Return the family name of this composite.

        Returns:
            `SearchProviderName.FREE_COMPOSITE`, which is a family and never a hit's provider.
        """
        return SearchProviderName.FREE_COMPOSITE

    @property
    def providers(self) -> tuple[SearchProviderName, ...]:
        """Return the free providers this composite queries, in priority order.

        Returns:
            The provider names, so a run record can say which free sources were consulted.
        """
        return tuple(provider.name for provider in self._providers)

    def search(self, query: PublicSearchQuery, /) -> SearchOutcome:
        """Fan one public query out and merge the answers into one capped outcome.

        Args:
            query: Validated public query, already inside the per-query result cap.

        Returns:
            One outcome whose hits come from every provider that answered, one per canonical URL,
            ordered by `result_order_key` and capped at the query's limit. Every provider failure
            and every hit the cap removed is recorded; nothing is invented to fill a gap.

        Raises:
            ValueError: If a provider answers a different query than the one it was given, which
                would make a merged outcome claim the wrong provenance.
        """
        outcomes = [provider.search(query) for provider in self._providers]
        merged: list[SearchResult] = []
        limits: list[SearchLimit] = []
        dropped = 0
        for outcome in outcomes:
            if outcome.query != query.text:
                raise ValueError("a provider answered a query it was not asked")
            merged.extend(outcome.results)
            limits.extend(outcome.limits)
            dropped += outcome.dropped_results
        deduped = dedupe_results(merged)
        kept = deduped.results[: query.limit]
        surviving = {result.url for result in kept}
        duplicates = tuple(
            duplicate for duplicate in deduped.duplicates if duplicate.canonical_url in surviving
        )
        dropped += len(deduped.results) - len(kept)
        return SearchOutcome(
            query=query.text,
            results=kept,
            limits=_unique_limits(limits),
            duplicates=duplicates,
            dropped_results=dropped,
        )

    def search_request(self, request: SearchRequest) -> tuple[SearchOutcome, ...]:
        """Answer a whole validated request, one outcome per query in the request's order.

        Args:
            request: Validated request, already inside the topic and query caps (D-24).

        Returns:
            One outcome per query, ordered as `SearchRequest.queries` orders them, so a caller can
            pair every outcome with the topic it serves. A query that yields nothing still has an
            outcome carrying its own limits.
        """
        return tuple(self.search(query) for query in request.queries)


def free_search_provider(http: SearchHttp) -> FreeSearchComposite:
    """Build the keyless free composite over one shared transport and cache.

    Args:
        http: Transport and URL-hash cache shared by the four free adapters, so one `httpx` client
            and one cache serve the whole family.

    Returns:
        The composite of Learn, MDN, Wikipedia and Stack Exchange, needing no credential (D-23).
    """
    return FreeSearchComposite(free_providers(http))


def build_search_provider(
    provider: str,
    *,
    api_key: SecretStr | str | None = None,
    transport: httpx.BaseTransport | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    cache_window_seconds: float = DEFAULT_CACHE_WINDOW_SECONDS,
    clock: Callable[[], float] | None = None,
) -> SearchProvider | None:
    """Build the configured search family, or report that the optional one is not configured.

    Args:
        provider: Family name from configuration: `free` (the keyless composite, the default) or
            `brave` (the optional keyed provider). Those are the two values
            `roleward.api.settings.SearchProvider` publishes.
        api_key: Brave credential when the `brave` family is selected, passed in by the composition
            root from the `ROLEWARD_SEARCH_API_KEY` setting. This adapter reads no environment
            variable itself, so the credential has exactly one source and never becomes module
            state; the free composite ignores the argument because it needs no key at all.
        transport: Optional transport for the offline suite's `httpx.MockTransport`.
        timeout_seconds: Per-request timeout in whole seconds.
        cache_window_seconds: How long one cached response document stays readable.
        clock: Optional monotonic clock for the cache, so a test can step the window.

    Returns:
        The free composite, the Brave adapter when a credential is configured, or `None` when the
        `brave` family is selected without one. A missing credential is not an error: an optional
        provider that nobody provisioned simply is not part of the run (D-23).

    Raises:
        ValueError: If `provider` is not a configurable family name, or the timeout or cache window
            is outside its documented bounds. Both are configuration defects.
    """
    try:
        family = SearchProviderName(provider)
    except ValueError as error:
        raise ValueError(
            "a search family is 'free' or 'brave'; any other value is not a documented provider"
        ) from error
    if family not in CONFIGURABLE_FAMILIES:
        raise ValueError(
            "only the 'free' composite and the optional 'brave' family are configurable; a single "
            "free provider is selected by building the composite without it"
        )
    if family is SearchProviderName.BRAVE:
        secret = _brave_credential(api_key)
        if secret is None:
            return None
        return BraveSearchProvider(
            _http_for(transport, timeout_seconds, cache_window_seconds, clock), api_key=secret
        )
    return free_search_provider(_http_for(transport, timeout_seconds, cache_window_seconds, clock))


def _http_for(
    transport: httpx.BaseTransport | None,
    timeout_seconds: int,
    cache_window_seconds: float,
    clock: Callable[[], float] | None,
) -> SearchHttp:
    """Build the one transport and cache a family shares.

    Args:
        transport: Optional transport, which the offline suite supplies.
        timeout_seconds: Per-request timeout in whole seconds.
        cache_window_seconds: How long one cached response document stays readable.
        clock: Optional monotonic clock for the cache.

    Returns:
        The transport and cache the family's adapters share.
    """
    return SearchHttp.build(
        transport=transport,
        timeout_seconds=timeout_seconds,
        cache_window_seconds=cache_window_seconds,
        clock=clock,
    )


def _brave_credential(api_key: SecretStr | str | None) -> SecretStr | None:
    """Read the optional Brave credential, treating an absent or blank one as not configured.

    Args:
        api_key: Credential from configuration, or `None` when the setting is empty.

    Returns:
        The credential as a `SecretStr`, or `None` when none was configured. A blank value is
        `None` rather than an error, because an optional provider that nobody provisioned is not a
        failure (D-23).
    """
    if api_key is None:
        return None
    secret = api_key if isinstance(api_key, SecretStr) else SecretStr(api_key)
    if not secret.get_secret_value().strip():
        return None
    return secret


def _unique_limits(limits: Sequence[SearchLimit]) -> tuple[SearchLimit, ...]:
    """Collapse repeated provider/reason pairs, keeping their first position.

    Args:
        limits: Limit records from every provider that answered.

    Returns:
        The limits with each provider/reason pair once, in the order it was first seen, so a
        provider that reported the same reason twice does not look like two failures.
    """
    seen: set[tuple[SearchProviderName, SearchLimitReason]] = set()
    unique: list[SearchLimit] = []
    for limit in limits:
        key = (limit.provider, limit.reason)
        if key in seen:
            continue
        seen.add(key)
        unique.append(limit)
    return tuple(unique)
