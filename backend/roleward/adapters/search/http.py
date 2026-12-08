"""Shared request plumbing for the search adapters: one bounded JSON GET and its failure mapping.

Every allowlisted provider answers the same shape of request — one HTTPS GET with query parameters
and a JSON object back — so the four free adapters and the optional Brave one share this module
instead of each re-implementing HTTP behaviour. It owns exactly four things.

* **One bounded exchange.** A request carries `Accept: application/json` and the adapter's user
  agent, no cookie and no credential of its own; the client's timeout covers connect, read, write
  and pool, and redirects are not followed at all, because an allowlisted search endpoint that
  answers a redirect is an unexpected status rather than something to chase.
* **One cache read.** The response document of a request URL is read from and written to the shared
  `UrlHashCache` under `roleward.engine.ports.search.url_hash`, so a repeat search inside the window
  makes no request and the key is a URL digest rather than the query text (D-24).
* **One failure vocabulary.** A status, a content type, a body and a transport error are reduced to
  the port's closed `SearchLimitReason`, and nothing else: the provider's own error text is read
  to tell a rate limit from an exhausted quota and is never returned, cached or logged.
* **One text rule.** A provider's title or snippet arrives escaped and marked up — Wikipedia's
  `<span class="searchmatch">`, Stack Exchange's HTML entities — so `normalise_provider_text`
  unescapes it, removes its tags, collapses it to one printable line and trims it to its ceiling.
  That is display normalisation of discovery text, not extraction: SEARCH.02's safe HTML extractor
  is what turns a fetched page into citable source text.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, cast

import httpx

from roleward.adapters.search.cache import DEFAULT_CACHE_WINDOW_SECONDS, UrlHashCache
from roleward.engine.ports.search import SearchLimitReason

#: Default timeout of one search request, in whole seconds (D-24 "30 s/fetch").
#:
#: It mirrors the server setting of the same name so an adapter built directly behaves like one
#: built from configuration; `tests/adapters/test_search_providers.py` pins the two together.
DEFAULT_TIMEOUT_SECONDS: Final[int] = 30

#: Upper bound of one search request timeout, in whole seconds (the D-24 setting's ceiling).
MAX_TIMEOUT_SECONDS: Final[int] = 60

#: Media type every provider answers with.
JSON_MEDIA_TYPE: Final[str] = "application/json"

#: Accept header of every request: a provider that answers anything else is a typed limit.
ACCEPT_HEADER: Final[str] = "application/json"

#: User agent of every request.
#:
#: Wikimedia's API policy asks clients to identify themselves, and a public documentation API may
#: rate-limit an anonymous client harder, so the agent names the project and carries no personal or
#: account detail. The host is the reserved documentation TLD, so it can never reach a real service.
USER_AGENT: Final[str] = "RolewardSearch/1.0 (public topic research; +https://roleward.invalid)"

#: Characters that open and close an inline markup tag in a provider's snippet or title.
#:
#: The tag body is bounded so a pathological string cannot make this expression expensive; the
#: pattern is only ever applied to a short discovery field and never to a fetched page.
TAG_PATTERN: Final[re.Pattern[str]] = re.compile(r"<[^>]{0,512}>")

#: A space left before punctuation by removing inline markup, closed up after whitespace collapse.
PUNCTUATION_SPACE_PATTERN: Final[re.Pattern[str]] = re.compile(r"\s+([,.;:!?%)\]])")

#: Top-level document keys that mark a provider's error envelope rather than a result list.
#:
#: The four allowlisted providers use at least one of them: Stack Exchange answers 200 with
#: `error_name` and `error_id`, Wikipedia answers with `error`, and the HTTP APIs of Learn and MDN
#: answer a JSON problem document under `error`. A document carrying one of these is never parsed as
#: results (D-24 "never fabricate a source").
ERROR_MARKER_KEYS: Final[tuple[str, ...]] = ("error", "error_name", "error_id", "errors")

#: Keys inside an error envelope whose text may explain which limit was hit.
ERROR_TEXT_KEYS: Final[tuple[str, ...]] = (
    "error",
    "error_name",
    "error_description",
    "message",
    "detail",
    "details",
)

#: Wording that marks a throttle rather than an exhausted allowance.
RATE_TEXT_MARKERS: Final[tuple[str, ...]] = (
    "rate limit",
    "rate_limit",
    "ratelimit",
    "too many requests",
    "throttl",
    "backoff",
)

#: Wording that marks an exhausted free allowance or a refused account.
QUOTA_TEXT_MARKERS: Final[tuple[str, ...]] = (
    "quota",
    "allowance",
    "subscription",
    "unauthorized",
    "forbidden",
    "payment",
)


@dataclass(frozen=True, slots=True)
class JsonFetch:
    """One answer from a search endpoint: a decoded document, a closed failure, or neither.

    Exactly one of `document` and `failure` is set: an exchange that produced a usable JSON object
    has no failure, and one that failed produced no document. The record exists so a provider never
    sees an `httpx` object and can never read a status or a body a run record must not carry.

    Attributes:
        document: The decoded JSON object, or `None` when the exchange failed.
        failure: Closed reason the exchange produced no document, or `None` on success.
        from_cache: Whether the document came from the cache instead of a request, which is how a
            repeat search proves it opened no socket.
    """

    document: Mapping[str, object] | None
    failure: SearchLimitReason | None
    from_cache: bool

    def __post_init__(self) -> None:
        """Prove exactly one of the document and the failure is present.

        Raises:
            ValueError: If both are set or neither is, which would make an outcome ambiguous at the
                provider that reads it.
        """
        if (self.document is None) == (self.failure is None):
            raise ValueError("a JSON fetch carries either a document or exactly one failure")

    @property
    def succeeded(self) -> bool:
        """Report whether a document is available.

        Returns:
            True when the exchange produced a document, whether from the network or the cache.
        """
        return self.document is not None

    def require_document(self) -> Mapping[str, object]:
        """Return the decoded document of a successful exchange.

        Returns:
            The decoded JSON object, so a provider reads results without a redundant `None` check
            after it has already branched on `failure`.

        Raises:
            ValueError: If the exchange failed, which a caller reaches only by skipping the failure
                check — a programmer error at the adapter rather than a provider outcome.
        """
        if self.document is None:
            raise ValueError("a failed JSON fetch carries no document to read")
        return self.document


class SearchHttp:
    """One `httpx` client and one URL-hash cache, shared by every provider of a family.

    The class holds a client and a cache and no state of its own: it never retries, never follows a
    redirect, never sends a cookie and never keeps a result. The client is injected so the offline
    suite answers every request from `httpx.MockTransport` and a live deployment uses the same code
    with a real transport.
    """

    def __init__(self, *, client: httpx.Client, cache: UrlHashCache) -> None:
        """Bind one client and one cache.

        Args:
            client: Configured client; its timeout and redirect policy decide the bounds of a call.
            cache: Shared URL-hash cache for response documents.
        """
        self._client = client
        self._cache = cache

    @classmethod
    def build(
        cls,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        cache_window_seconds: float = DEFAULT_CACHE_WINDOW_SECONDS,
        clock: Callable[[], float] | None = None,
    ) -> SearchHttp:
        """Build one search transport with its client and its cache.

        Args:
            transport: Optional transport, which the offline suite supplies as an
                `httpx.MockTransport`; `None` uses the client's default network transport.
            timeout_seconds: Per-request timeout in whole seconds, from 1 to
                `MAX_TIMEOUT_SECONDS`.
            cache_window_seconds: How long one cached document stays readable.
            clock: Optional monotonic clock for the cache, so a test can step the window.

        Returns:
            A transport that contacts nothing except through the given transport.

        Raises:
            ValueError: If the timeout is outside 1..`MAX_TIMEOUT_SECONDS` or the cache window is
                not positive, both of which are configuration defects rather than runtime outcomes.
        """
        timeout = _checked_timeout(timeout_seconds)
        cache = (
            UrlHashCache(window_seconds=cache_window_seconds)
            if clock is None
            else UrlHashCache(window_seconds=cache_window_seconds, clock=clock)
        )
        client = httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(timeout),
            follow_redirects=False,
            headers={"Accept": ACCEPT_HEADER, "User-Agent": USER_AGENT},
        )
        return cls(client=client, cache=cache)

    @property
    def cache(self) -> UrlHashCache:
        """Return the cache this transport reads and writes.

        Returns:
            The shared cache, for a composition root that wants to clear or inspect it.
        """
        return self._cache

    def fetch_json(
        self,
        locator: str,
        params: Mapping[str, str],
        *,
        headers: Mapping[str, str] | None = None,
    ) -> JsonFetch:
        """Fetch one search endpoint and decode its JSON object, or report why it did not.

        Args:
            locator: Absolute endpoint URL, without parameters.
            params: Query parameters, all as text so encoding is deterministic.
            headers: Optional extra request headers, for example a provider's credential header.

        Returns:
            The decoded document, a cached copy of it, or one closed failure reason. Nothing is
            raised for a provider condition: a rate limit, an exhausted quota, an unexpected status,
            an unreadable body, a non-JSON content type and a transport failure are all values
            (D-24).
        """
        request = self._client.build_request(
            "GET", locator, params=dict(params), headers=dict(headers or {})
        )
        url = str(request.url)
        cached = self._cache.get(url)
        if cached is not None:
            return JsonFetch(document=cached, failure=None, from_cache=True)
        try:
            response = self._client.send(request)
        except httpx.HTTPError:
            return JsonFetch(
                document=None, failure=SearchLimitReason.TRANSPORT_FAILED, from_cache=False
            )
        status_failure = _status_reason(response.status_code)
        if status_failure is not None:
            return JsonFetch(document=None, failure=status_failure, from_cache=False)
        if not _is_json(response):
            return JsonFetch(
                document=None,
                failure=SearchLimitReason.UNSUPPORTED_CONTENT_TYPE,
                from_cache=False,
            )
        try:
            decoded: object = json.loads(response.content)
        except ValueError:
            return JsonFetch(
                document=None,
                failure=SearchLimitReason.MALFORMED_RESPONSE,
                from_cache=False,
            )
        if not isinstance(decoded, Mapping):
            return JsonFetch(
                document=None,
                failure=SearchLimitReason.MALFORMED_RESPONSE,
                from_cache=False,
            )
        document = cast("Mapping[str, object]", decoded)
        error_failure = document_error_reason(document)
        if error_failure is not None:
            return JsonFetch(document=None, failure=error_failure, from_cache=False)
        self._cache.put(url, document)
        return JsonFetch(document=document, failure=None, from_cache=False)

    def close(self) -> None:
        """Close the underlying client and release its connection pool."""
        self._client.close()


def document_error_reason(document: Mapping[str, object]) -> SearchLimitReason | None:
    """Classify a provider error envelope, so it is never read as a result list.

    The document's own error text is inspected only to tell a throttle from an exhausted allowance;
    nothing from it is returned, cached or logged. Matching is case-folded and substring-based
    because the four free providers word the same condition differently ("You have exceeded your
    quota", `throttle_violation`, "backoff").

    Args:
        document: Decoded JSON object a provider returned.

    Returns:
        `QUOTA_EXHAUSTED` when the envelope names an exhausted allowance or a refused account,
        `RATE_LIMITED` when it names a throttle, `MALFORMED_RESPONSE` when it is an error envelope
        of another kind, and `None` when the document carries no error marker and may be parsed as
        results.
    """
    if not any(key in document for key in ERROR_MARKER_KEYS):
        return None
    wording = _error_wording(document).casefold()
    # Quota wording is checked first because a quota refusal often also says "ratelimited": an
    # exhausted allowance is the actionable condition and a throttle is its symptom.
    if any(marker in wording for marker in QUOTA_TEXT_MARKERS):
        return SearchLimitReason.QUOTA_EXHAUSTED
    if any(marker in wording for marker in RATE_TEXT_MARKERS):
        return SearchLimitReason.RATE_LIMITED
    return SearchLimitReason.MALFORMED_RESPONSE


def normalise_provider_text(value: object, ceiling: int) -> str:
    """Collapse one provider text field into a single printable line inside its ceiling.

    Args:
        value: Raw field from a provider response, escaped and possibly marked up.
        ceiling: Most characters to keep.

    Returns:
        The unescaped, tag-free, whitespace-collapsed, printable text, trimmed at a word boundary to
        at most `ceiling` characters. An absent, empty or non-text field yields the empty string,
        which is how a hit says "the provider published no summary" instead of inventing one. The
        trim is display normalisation of discovery text, never a shortened quotation.
    """
    if not isinstance(value, str):
        return ""
    plain = html.unescape(TAG_PATTERN.sub(" ", value))
    printable = "".join(character if character.isprintable() else " " for character in plain)
    # Markup is replaced by a space so two block elements never run together, which leaves a space
    # before punctuation an inline tag preceded; closing it up restores what the reader saw.
    text = PUNCTUATION_SPACE_PATTERN.sub(r"\1", " ".join(printable.split()))
    if len(text) <= ceiling:
        return text
    cut = text[:ceiling]
    boundary = cut.rfind(" ")
    # Cutting at a word boundary keeps a trimmed snippet readable; a single long token has none, so
    # it is cut at the ceiling rather than dropped.
    if boundary > 0:
        cut = cut[:boundary]
    return cut.rstrip()


def absolute_locator(value: object, *, base: str) -> str | None:
    """Resolve one provider locator against its site, refusing anything that is not a path or URL.

    Two providers publish a mix of absolute and site-relative locators (MDN's `mdn_url`, sometimes
    Learn's `url`), so a relative one is completed against the provider's own https base instead of
    being dropped. Nothing else is filled in: an empty or non-text locator yields `None`, and the
    hit is dropped rather than pointing somewhere nobody published.

    Args:
        value: Locator exactly as the provider returned it.
        base: Provider's own https origin, for example `https://developer.mozilla.org`.

    Returns:
        An absolute locator, or `None` when the value is not text, is empty, or is a locator of
        another scheme rather than a path.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.startswith("//"):
        return f"https:{text}"
    if text.startswith("/"):
        return f"{base.rstrip('/')}{text}"
    if text.startswith(("http://", "https://")):
        return text
    return None


def items_of(document: Mapping[str, object], key: str) -> Sequence[object] | None:
    """Read one list field of a document without assuming its contents are usable.

    Args:
        document: Decoded JSON object a provider returned.
        key: Name of the list field, for example `results`.

    Returns:
        The list's entries, or `None` when the field is missing or is not a list. The caller decides
        whether that is a malformed response; this helper never raises on provider data.
    """
    value = document.get(key)
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return cast("Sequence[object]", value)
    return None


def mapping_of(value: object) -> Mapping[str, object] | None:
    """Read one entry of a result list as an object, or `None` when it is not one.

    Args:
        value: Entries of a provider's result list.

    Returns:
        The entry as a mapping, or `None` when it is a scalar or a list, which a provider's shape
        never allows.
    """
    if isinstance(value, Mapping):
        return cast("Mapping[str, object]", value)
    return None


def int_field(document: Mapping[str, object], key: str) -> int | None:
    """Read one integer field, refusing a boolean or a numeric string.

    Args:
        document: Decoded JSON object a provider returned.
        key: Field name, for example `quota_remaining`.

    Returns:
        The integer, or `None` when the field is missing or is not an integer. A bool is rejected
        because `True` would silently read as `1`.
    """
    value = document.get(key)
    if type(value) is int:
        return value
    return None


def _checked_timeout(timeout_seconds: int) -> int:
    """Validate a request timeout against the documented bounds.

    Args:
        timeout_seconds: Candidate timeout in whole seconds.

    Returns:
        The timeout unchanged.

    Raises:
        ValueError: If the timeout is not a whole number from 1 to `MAX_TIMEOUT_SECONDS`.
    """
    if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= MAX_TIMEOUT_SECONDS:
        raise ValueError(
            f"a search timeout is a whole number of seconds from 1 to {MAX_TIMEOUT_SECONDS}"
        )
    return timeout_seconds


def _status_reason(status: int) -> SearchLimitReason | None:
    """Map one HTTP status onto the closed limit vocabulary.

    Args:
        status: Response status code the provider answered with.

    Returns:
        `RATE_LIMITED` for 429, `QUOTA_EXHAUSTED` for the payment and refusal codes (402/403),
        `UNEXPECTED_STATUS` for any other status outside 2xx, and `None` for a successful one.
    """
    if 200 <= status <= 299:
        return None
    if status == 429:
        return SearchLimitReason.RATE_LIMITED
    if status in {402, 403}:
        return SearchLimitReason.QUOTA_EXHAUSTED
    return SearchLimitReason.UNEXPECTED_STATUS


def _is_json(response: httpx.Response) -> bool:
    """Report whether a response declared a JSON media type.

    Args:
        response: Response a provider answered with.

    Returns:
        True when the declared media type is `application/json` or a `+json` type; a missing header,
        an HTML error page or a plain-text refusal is False, because a body that is not declared as
        JSON must not be parsed as if it were.
    """
    header = response.headers.get("content-type", "")
    if not isinstance(header, str):
        return False
    media_type = header.split(";", 1)[0].strip().casefold()
    return media_type == JSON_MEDIA_TYPE or media_type.endswith("+json")


def _error_wording(document: Mapping[str, object]) -> str:
    """Collect the error wording of an envelope, one level deep, as plain text.

    Args:
        document: Decoded JSON object a provider returned.

    Returns:
        The text of the documented error fields, joined by spaces. Only those fields are read, so a
        result list that happens to carry a `message` elsewhere is not mistaken for an error.
    """
    parts: list[str] = []
    for key in ERROR_TEXT_KEYS:
        value = document.get(key)
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, Mapping):
            nested = cast("Mapping[str, object]", value)
            parts.extend(
                item for item in nested.values() if isinstance(item, str) and len(item) <= 512
            )
    return " ".join(parts)
