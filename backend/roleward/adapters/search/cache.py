"""The URL-hash response cache the search adapters share (D-24 "a cache keyed by URL hash").

D-24 fixes two properties and this module implements exactly them. A search response is cached
under `roleward.engine.ports.search.url_hash` of its request URL — a SHA-256 digest, never the query
text — so a repeat search inside the window reads one hash and opens no socket. And the cache lives
beside the transport rather than inside a provider: the free composite and the optional Brave
adapter share one `UrlHashCache`, so a page found by two providers' overlapping queries costs one
request per provider endpoint and not one per provider per repeat.

Three rules keep the cache honest and bounded:

* **A window, not forever.** An entry older than `window_seconds` is gone, so a snippet the cache
  replays is one a provider published inside the documented window. A snippet is discovery text, but
  a stale page title is still a page that no longer exists.
* **A ceiling, not unbounded.** At most `max_entries` documents are kept; when the cache is full the
  oldest entry is evicted first, so a long run cannot grow a server process without limit.
* **A document, not a decision.** Only a JSON object a provider returned is stored. A failure, an
  error envelope and a partially parsed hit list are never cached, so one provider's rate limit can
  never be replayed as another query's answer.

The clock is injected (`time.monotonic` by default) and never read from a wall clock, so the window
is immune to a system time change and a test can step it deterministically. Nothing here logs: a key
is a digest of a public URL, but the cache stores provider text and no log line needs it.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from threading import Lock
from typing import Final

from roleward.engine.ports.search import url_hash

#: Default cache window, in seconds, for one search response document.
#:
#: D-24 requires a cache window and fixes no number; fifteen minutes keeps a research run's repeat
#: searches free while keeping a replayed title inside the freshness a topic overview needs. It is
#: adapter configuration until an operator setting exists, so a deployment narrows it without a
#: contract change.
DEFAULT_CACHE_WINDOW_SECONDS: Final[float] = 900.0

#: Most response documents one cache keeps before evicting its oldest entry.
MAX_CACHE_ENTRIES: Final[int] = 512


@dataclass(frozen=True, slots=True)
class CachedDocument:
    """One cached JSON object and the moment it was stored.

    Attributes:
        document: The provider's decoded JSON object, exactly as it was parsed.
        stored_at: Value of the injected clock when the document was stored, in seconds.
    """

    document: Mapping[str, object]
    stored_at: float


class UrlHashCache:
    """A bounded, windowed map from a URL hash to the JSON document that URL returned.

    The class is thread-safe because one server process may answer two requests at once; the lock
    covers only the dictionary operations and never a request, so no caller waits on a socket while
    holding it.
    """

    def __init__(
        self,
        *,
        window_seconds: float = DEFAULT_CACHE_WINDOW_SECONDS,
        max_entries: int = MAX_CACHE_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Build one cache with its window, ceiling and clock.

        Args:
            window_seconds: How long one entry stays readable; must be positive and finite.
            max_entries: Most documents to keep; must be positive.
            clock: Monotonic clock in seconds, injected so a test can step time without sleeping.

        Raises:
            ValueError: If the window is not a positive finite number or the ceiling is not a
                positive integer, both of which are configuration defects rather than runtime
                outcomes.
        """
        self._window = _positive_seconds(window_seconds)
        self._max_entries = _positive_count(max_entries)
        self._clock = clock
        self._entries: dict[str, CachedDocument] = {}
        self._lock = Lock()

    @property
    def window_seconds(self) -> float:
        """Return how long one entry stays readable.

        Returns:
            The configured window, in seconds.
        """
        return self._window

    def key_for(self, locator: str) -> str:
        """Return the cache key of one request locator.

        Args:
            locator: Absolute request URL, including any query parameters.

        Returns:
            The lowercase SHA-256 digest of the locator's canonical form, so callers can show that a
            key is a URL hash and carries no query text.

        Raises:
            ValueError: If the locator cannot be canonicalised.
        """
        return url_hash(locator)

    def get(self, locator: str) -> Mapping[str, object] | None:
        """Return the cached document of one locator when it is still inside the window.

        Args:
            locator: Absolute request URL the caller is about to fetch.

        Returns:
            The stored document, or `None` when no entry exists or the entry has expired. An expired
            entry is removed as it is read, so a stale document cannot be served later.
        """
        key = self.key_for(locator)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if self._clock() - entry.stored_at > self._window:
                del self._entries[key]
                return None
            return entry.document

    def put(self, locator: str, document: Mapping[str, object]) -> None:
        """Store one document, evicting the oldest entry when the cache is full.

        Args:
            locator: Absolute request URL the document answers.
            document: Decoded JSON object the provider returned.
        """
        key = self.key_for(locator)
        stored_at = self._clock()
        with self._lock:
            self._entries[key] = CachedDocument(document=document, stored_at=stored_at)
            while len(self._entries) > self._max_entries:
                oldest = min(self._entries.items(), key=lambda item: item[1].stored_at)[0]
                del self._entries[oldest]

    def keys(self) -> tuple[str, ...]:
        """Return the hashes this cache currently holds, in sorted order.

        Returns:
            The keys, sorted, so a test or a diagnostic can show that every key is a URL hash rather
            than a query string. No locator or document is returned.
        """
        with self._lock:
            return tuple(sorted(self._entries))

    def clear(self) -> None:
        """Drop every entry, which a caller does when a provider's configuration changes."""
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        """Return how many documents the cache currently holds.

        Returns:
            The entry count, including entries that have not yet been read and expired.
        """
        with self._lock:
            return len(self._entries)


def _positive_seconds(value: float) -> float:
    """Validate a configured window as a positive, finite number of seconds.

    Args:
        value: Candidate window in seconds.

    Returns:
        The window as a float.

    Raises:
        ValueError: If the value is not a positive finite number of seconds.
    """
    window = float(value)
    if not 0 < window < float("inf"):
        raise ValueError("a cache window must be a positive, finite number of seconds")
    return window


def _positive_count(value: int) -> int:
    """Validate a configured ceiling as a positive entry count.

    Args:
        value: Candidate entry ceiling.

    Returns:
        The ceiling unchanged.

    Raises:
        ValueError: If the value is not a positive integer.
    """
    if type(value) is not int or value < 1:
        raise ValueError("a cache ceiling must be a positive integer")
    return value
