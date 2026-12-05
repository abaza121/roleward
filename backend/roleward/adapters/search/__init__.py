"""Search adapters: the free provider composite, its URL-hash cache and the optional Brave adapter.

`roleward.engine.ports.search` declares the seam — one validated public query in, normalised and
capped hits out, with every provider failure reduced to a closed limit reason. This package is its
implementation and nothing else:

* `providers` holds the five allowlisted adapters (Microsoft Learn, MDN, Wikipedia, Stack Exchange
  and Brave) and the text/locator normalisation they share;
* `composite` fans one query out to the free adapters, deduplicates by canonical URL and builds a
  family from configuration, returning `None` for the optional Brave family when no credential is
  configured;
* `http` is the one bounded JSON GET those adapters share, with the status, content-type and error-
  envelope mapping that turns a provider condition into a `SearchLimitReason`;
* `cache` is the URL-hash response cache D-24 requires, keyed by a digest of the request URL rather
  than by the query text.

Nothing here reads the environment, opens a socket outside the injected `httpx` client, or logs. A
composition root passes settings in and receives an adapter out, which is why the module exposes
builders rather than module-level instances.
"""

from __future__ import annotations

from .cache import DEFAULT_CACHE_WINDOW_SECONDS, MAX_CACHE_ENTRIES, CachedDocument, UrlHashCache
from .composite import (
    CONFIGURABLE_FAMILIES,
    FreeSearchComposite,
    build_search_provider,
    free_search_provider,
)
from .http import (
    ACCEPT_HEADER,
    DEFAULT_TIMEOUT_SECONDS,
    JSON_MEDIA_TYPE,
    MAX_TIMEOUT_SECONDS,
    USER_AGENT,
    JsonFetch,
    SearchHttp,
    absolute_locator,
    document_error_reason,
    normalise_provider_text,
)
from .providers import (
    BRAVE_SEARCH_ENDPOINT,
    BRAVE_TOKEN_HEADER,
    LEARN_SEARCH_ENDPOINT,
    MDN_SEARCH_ENDPOINT,
    STACK_EXCHANGE_SEARCH_ENDPOINT,
    WIKIPEDIA_API_ENDPOINT,
    BraveSearchProvider,
    MdnSearchProvider,
    MicrosoftLearnSearchProvider,
    ParsedHits,
    StackExchangeSearchProvider,
    WikipediaSearchProvider,
    free_providers,
)

__all__ = [
    "ACCEPT_HEADER",
    "BRAVE_SEARCH_ENDPOINT",
    "BRAVE_TOKEN_HEADER",
    "CONFIGURABLE_FAMILIES",
    "DEFAULT_CACHE_WINDOW_SECONDS",
    "DEFAULT_TIMEOUT_SECONDS",
    "JSON_MEDIA_TYPE",
    "LEARN_SEARCH_ENDPOINT",
    "MAX_CACHE_ENTRIES",
    "MAX_TIMEOUT_SECONDS",
    "MDN_SEARCH_ENDPOINT",
    "STACK_EXCHANGE_SEARCH_ENDPOINT",
    "USER_AGENT",
    "WIKIPEDIA_API_ENDPOINT",
    "BraveSearchProvider",
    "CachedDocument",
    "FreeSearchComposite",
    "JsonFetch",
    "MdnSearchProvider",
    "MicrosoftLearnSearchProvider",
    "ParsedHits",
    "SearchHttp",
    "StackExchangeSearchProvider",
    "UrlHashCache",
    "WikipediaSearchProvider",
    "absolute_locator",
    "build_search_provider",
    "document_error_reason",
    "free_providers",
    "free_search_provider",
    "normalise_provider_text",
]
