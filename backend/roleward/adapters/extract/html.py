"""Bounded HTML extraction over `httpx` and BeautifulSoup, with no ambient authority.

This is the L2/SEARCH.02 implementation of the `ContentExtractor` port (plan section 7.6; LKRES
section 4 step 5). It fetches one approved public locator, applies the port's safety gate, extracts
main content with a per-host selector and returns either exact citation spans or a metadata-only
result. The port module states the policy; this module is the one place it meets a socket, a parser
and a clock.

The fetch is deliberately small
-------------------------------
`httpx` is used without redirect following, without environment proxies, without a cookie jar
across hops, without authentication and without HTTP/2. A redirect is a new destination, so the
adapter follows it itself: the new locator is checked for the https scheme, the exact host allowlist
and the resolved-address rules before the next request exists. The chain is capped, and the time
budget covers every hop and the one permitted transient retry rather than each attempt separately.
A response is read chunk by chunk against the 2 MiB ceiling and never truncated; a read that crosses
either cap raises one typed refusal. The request carries only a user agent, an HTML accept header
and an identity encoding, so a server cannot rely on a cookie, a credential or a compressed body
bomb.

Content is evidence, not code
-----------------------------
BeautifulSoup parses the already-decoded markup with Python's `html.parser`. No script is executed,
no browser, shell or subprocess is started, and no external entity is fetched. `script`, `style`,
`noscript`, `iframe`, forms, navigation, banners, sidebars, footers and other boilerplate are
removed before text is collected. Text is collected block by block, whitespace is collapsed inside
a block and blocks are separated by a blank line, so the returned text is deterministic and every
paragraph span is a precise slice of it.

Per-host selectors and the generic fallback
-------------------------------------------
Microsoft Learn, MDN, Wikipedia and Stack Exchange each have a selector list derived from the
publisher's documented markup. A selector that does not match does **not** fall through to a guess
by default: the result is metadata-only, because an inferred boundary on a page whose own structure
is absent would be a fabricated passage. Two explicit exceptions exist. The generic fallback serves
an allowlisted host with no dedicated profile — the optional Brave search host today — and a host in
`HEURISTIC_FALLBACK_PROFILES` — Stack Overflow today — uses that same list when none of its own
selectors matches, so a page served without its documented post-body class still yields an honest
boundary. Both report `ExtractionMode.HEURISTIC` with `ExtractionReason.GENERIC_FALLBACK`, so a
caller can treat the boundary as weaker evidence.

A Stack Exchange result's locator is the page host where the post lives, not the API host, so
`stackoverflow.com` and `www.stackoverflow.com` are admitted for extraction beside the API host.
Both page hosts are reviewed here, where their selector and rights record live, and are
citation-only like every other approved publisher.

Rights-first metadata-only
--------------------------
A host's reviewed rights live in `HostRights`. The default is citation-only for every approved
publisher: the extractor stores exact spans for the learner, never a redistribution copy. When the
rights are unknown or metadata-only, when the page asks not to be indexed or excerpted, when the
selector does not match, when the title is missing or when the markup is too damaged to read, the
result is `ExtractionMode.METADATA_ONLY`: title, publisher, locator, licence and attribution are
kept, `text` is `None`, `spans` is empty and `reason` names the cause (IDD section 4.3; LK-03).

Offline by construction
-----------------------
The transport and the address resolver are injected. Production uses `httpx`'s TLS-verifying
transport and `socket.getaddrinfo`; the adapter tests use `httpx.MockTransport` and a synthetic
resolver, so the suite never resolves a public name or opens a socket. The clock and the current
time are injected too, so a `fetched_at` value and a timeout can be proved without sleeping.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Final, cast
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from bs4.element import (
    Comment,
    Declaration,
    Doctype,
    NavigableString,
    ProcessingInstruction,
    Tag,
)
from bs4.exceptions import ParserRejectedMarkup

from roleward.engine.contracts.base import content_hash_of
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceSpan,
    SourceVisibility,
    normalise_source_text,
)
from roleward.engine.ports.extract import (
    ALLOWED_CONTENT_TYPES,
    BASE_ALLOWED_HOSTS,
    HOST_NOT_ALLOWED_MESSAGE,
    HTTP_STATUS_MESSAGE,
    INVALID_LOCATOR_MESSAGE,
    MAX_FETCH_SECONDS,
    MAX_REDIRECTS,
    MAX_SOURCE_BYTES,
    MAX_SPANS_PER_SOURCE,
    MAX_TRANSIENT_RETRIES,
    OPTIONAL_ALLOWED_HOSTS,
    REDIRECT_LIMIT_MESSAGE,
    SOURCE_KIND,
    SPAN_INDEX_STATE,
    TIMEOUT_MESSAGE,
    TOO_LARGE_MESSAGE,
    TRANSPORT_FAILURE_MESSAGE,
    UNDECODABLE_MESSAGE,
    UNSAFE_ADDRESS_MESSAGE,
    UNSUPPORTED_CONTENT_TYPE_MESSAGE,
    UNSUPPORTED_SCHEME_MESSAGE,
    ExtractedSource,
    ExtractionError,
    ExtractionMode,
    ExtractionReason,
    ExtractionRefusal,
    ExtractionRequest,
    raw_content_hash,
)
from roleward.engine.ports.source_acquisition import SourceAcquisitionError, canonical_locator
from roleward.engine.ports.topic_research import PassageReuse

#: The one user agent a fetch presents. It names no account, person or contact detail.
USER_AGENT: Final[str] = "RolewardSourceExtractor/1.0"

#: Headers every request carries. There is deliberately no cookie, authorization or referer here.
REQUEST_HEADERS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "User-Agent": USER_AGENT,
        "Accept": "text/html, application/xhtml+xml;q=0.9",
        "Accept-Encoding": "identity",
    }
)

#: Status codes that start a redirect. The adapter follows them itself so every hop is validated.
REDIRECT_STATUSES: Final[frozenset[int]] = frozenset({301, 302, 303, 307, 308})

#: Transient statuses that earn the one retry. A rate-limit or a client error is not retried; the
#: caller reports the source as limited instead of hammering a host that asked it to stop.
RETRYABLE_STATUSES: Final[frozenset[int]] = frozenset({502, 503, 504})

#: Cloud metadata endpoints, refused explicitly even though their ranges are already non-global.
#: Naming them documents the rule D-24 and Engine Spec T23 fix.
METADATA_ADDRESSES: Final[frozenset[str]] = frozenset(
    {
        "169.254.169.254",  # AWS, GCP and Azure IMDS.
        "169.254.170.2",  # AWS ECS task metadata.
        "100.100.100.200",  # Alibaba Cloud metadata.
        "fd00:ec2::254",  # AWS IPv6 IMDS.
    }
)

#: The well-known NAT64 prefix. An address inside it is a translated IPv4 destination, so the
#: embedded IPv4 address must pass the same public-unicast rule; otherwise `64:ff9b::7f00:1` would
#: look global while naming IPv4 loopback.
NAT64_PREFIX: Final[ipaddress.IPv6Network] = ipaddress.IPv6Network("64:ff9b::/96")

#: Directives that make a page metadata-only: each one refuses indexing, archiving or a snippet.
ROBOTS_FORBIDDEN: Final[frozenset[str]] = frozenset({"noindex", "noarchive", "nosnippet", "none"})

#: Tags removed before text is collected. They either carry code, navigation or page chrome.
PRUNE_TAGS: Final[frozenset[str]] = frozenset(
    {
        "script",
        "style",
        "noscript",
        "template",
        "iframe",
        "object",
        "embed",
        "svg",
        "canvas",
        "form",
        "button",
        "input",
        "select",
        "option",
        "textarea",
        "nav",
        "header",
        "footer",
        "aside",
        "dialog",
        "menu",
    }
)

#: Block-level tags whose boundaries become paragraph breaks in the extracted text.
BLOCK_TAGS: Final[frozenset[str]] = frozenset(
    {
        "address",
        "article",
        "blockquote",
        "caption",
        "dd",
        "details",
        "div",
        "dl",
        "dt",
        "figcaption",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "ol",
        "p",
        "pre",
        "section",
        "summary",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "ul",
    }
)

#: ARIA roles that describe page chrome rather than main content.
BOILERPLATE_ROLES: Final[frozenset[str]] = frozenset(
    {"banner", "complementary", "contentinfo", "menu", "menubar", "navigation", "search"}
)

#: Exact class or id tokens that mark page chrome. Matching a token, never a substring, keeps a
#: content class such as `navigation-concepts` from being removed by accident.
BOILERPLATE_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "advert",
        "advertisement",
        "banner",
        "breadcrumb",
        "breadcrumbs",
        "catlinks",
        "consent",
        "cookie",
        "cookies",
        "edit",
        "editsection",
        "footer",
        "header",
        "menu",
        "metadata",
        "mw-editsection",
        "nav",
        "navigation",
        "noprint",
        "printfooter",
        "related",
        "share",
        "sidebar",
        "skip",
        "social",
        "toc",
    }
)

#: Depth at which the DOM walk refuses to continue. A page nested deeper than this is treated as
#: malformed and becomes metadata-only instead of risking a recursion failure.
MAX_DOM_DEPTH: Final[int] = 100

#: Extraction states stored in `SourceSnapshot.extraction_status`.
EXTRACTED_STATUS: Final[str] = "extracted"
HEURISTIC_STATUS: Final[str] = "heuristic"
METADATA_ONLY_STATUS: Final[str] = "metadata_only"

#: `charset` parameter of a media type, with or without quotes.
_CHARSET_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"charset\s*=\s*[\"']?([A-Za-z0-9_.:-]+)", re.IGNORECASE
)

#: Separators a robots directive list uses.
_ROBOTS_SPLIT: Final[re.Pattern[str]] = re.compile(r"[,\s;]+")

#: Separators of a class attribute when BeautifulSoup returns it as one string.
_TOKEN_SPLIT: Final[re.Pattern[str]] = re.compile(r"[^a-z0-9]+")


class SelectorProfile(StrEnum):
    """The main-content selector family one host uses.

    Attributes:
        LEARN: Microsoft Learn, whose article body sits inside `main`.
        MDN: MDN Web Docs, whose article sits inside `main article`.
        WIKIPEDIA: Wikipedia, whose rendered article sits inside `#mw-content-text`.
        STACK_OVERFLOW: Stack Exchange pages, whose post bodies carry `.js-post-body`.
        GENERIC: A host with no dedicated profile. It reports a heuristic extraction.
    """

    LEARN = "learn"
    MDN = "mdn"
    WIKIPEDIA = "wikipedia"
    STACK_OVERFLOW = "stack_overflow"
    GENERIC = "generic"


#: Selector list per profile, tried in order. The lists are fixed data, never caller input, so a
#: selector cannot become a query language or a way to reach another document.
PROFILE_SELECTORS: Final[Mapping[SelectorProfile, tuple[str, ...]]] = MappingProxyType(
    {
        SelectorProfile.LEARN: ("main", "main#main", "article"),
        SelectorProfile.MDN: ("main article", "article.main-page-content", "main"),
        SelectorProfile.WIKIPEDIA: ("#mw-content-text", "main"),
        SelectorProfile.STACK_OVERFLOW: (".js-post-body", ".s-prose", "article"),
        SelectorProfile.GENERIC: ("main", "article", "[role=main]", "#content", "body"),
    }
)

#: Profiles whose own selectors may fall back to the generic list when none of them matches. A
#: Stack Overflow page served without `.js-post-body` is still a real page, so its generic boundary
#: is used and reported heuristic instead of discarding the whole source; a profile not named here
#: stays metadata-only, because an inferred boundary on a page without its documented structure
#: would be a fabricated passage.
HEURISTIC_FALLBACK_PROFILES: Final[frozenset[SelectorProfile]] = frozenset(
    {SelectorProfile.STACK_OVERFLOW}
)

#: Page hosts this adapter admits for extraction in addition to the port's base allowlist. The
#: port's `BASE_ALLOWED_HOSTS` names the endpoints of the free search composite; the locator a Stack
#: Exchange result carries is the page host where the post lives, so that host is reviewed and
#: admitted here, where its selector and rights record live. Membership is fixed data and exact,
#: never a suffix or a pattern, so this addition reaches no host that the two entries do not name.
EXTRACTION_PAGE_HOSTS: Final[frozenset[str]] = frozenset(
    {
        "stackoverflow.com",
        "www.stackoverflow.com",
    }
)


@dataclass(frozen=True, slots=True)
class HostRights:
    """Reviewed publisher, licence and reuse policy of one approved host.

    Attributes:
        publisher: Human-readable publisher or site name stored on the snapshot.
        licence: Human-readable licence statement. It stays non-empty when the licence is unknown,
            in which case it says so, because a blank licence is not an honest review record.
        reuse: What the source permits. `CITATION_ONLY` is the default for public documentation;
            `METADATA_ONLY` forces a metadata-only extraction whatever the page contains.
        profile: Main-content selector family the host uses.
    """

    publisher: str
    licence: str
    reuse: PassageReuse
    profile: SelectorProfile

    def __post_init__(self) -> None:
        """Prove the rights record can be stored and displayed.

        Raises:
            ValueError: If the publisher or licence is blank, the reuse is not a `PassageReuse`
                member, or the profile is not a `SelectorProfile` member.
        """
        for name in ("publisher", "licence"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"host rights need a non-empty {name}")
        if type(self.reuse) is not PassageReuse:
            raise ValueError("host rights name one PassageReuse member")
        if type(self.profile) is not SelectorProfile:
            raise ValueError("host rights name one SelectorProfile member")


#: Default rights and selectors for every approved host. Each licence is the publisher's own
#: documented content licence at the time of review; the extractor is citation-only regardless, so
#: no source here is upgraded to redistribution.
DEFAULT_HOST_RIGHTS: Final[Mapping[str, HostRights]] = MappingProxyType(
    {
        "learn.microsoft.com": HostRights(
            publisher="Microsoft Learn",
            licence="CC BY 4.0 (Microsoft Learn documentation)",
            reuse=PassageReuse.CITATION_ONLY,
            profile=SelectorProfile.LEARN,
        ),
        "developer.mozilla.org": HostRights(
            publisher="MDN Web Docs",
            licence="CC BY-SA 2.5 (MDN content)",
            reuse=PassageReuse.CITATION_ONLY,
            profile=SelectorProfile.MDN,
        ),
        "en.wikipedia.org": HostRights(
            publisher="Wikipedia",
            licence="CC BY-SA 4.0 (Wikipedia text)",
            reuse=PassageReuse.CITATION_ONLY,
            profile=SelectorProfile.WIKIPEDIA,
        ),
        "api.stackexchange.com": HostRights(
            publisher="Stack Exchange",
            licence="CC BY-SA 4.0 (Stack Exchange network; older posts may be 2.5 or 3.0)",
            reuse=PassageReuse.CITATION_ONLY,
            profile=SelectorProfile.STACK_OVERFLOW,
        ),
        "stackoverflow.com": HostRights(
            publisher="Stack Overflow",
            licence="CC BY-SA 4.0 (Stack Overflow posts; older posts may be 2.5 or 3.0)",
            reuse=PassageReuse.CITATION_ONLY,
            profile=SelectorProfile.STACK_OVERFLOW,
        ),
        "www.stackoverflow.com": HostRights(
            publisher="Stack Overflow",
            licence="CC BY-SA 4.0 (Stack Overflow posts; older posts may be 2.5 or 3.0)",
            reuse=PassageReuse.CITATION_ONLY,
            profile=SelectorProfile.STACK_OVERFLOW,
        ),
        "api.search.brave.com": HostRights(
            publisher="Brave Search",
            licence="Search-provider terms, not reviewed for redistribution; citation only",
            reuse=PassageReuse.CITATION_ONLY,
            profile=SelectorProfile.GENERIC,
        ),
    }
)

#: One address resolver: host and port in, textual IP addresses out. Production passes
#: `socket.getaddrinfo`; tests pass a synthetic resolver so no name leaves the machine.
type AddressResolver = Callable[[str, int], Sequence[str]]


@dataclass(frozen=True, slots=True)
class _Deadline:
    """One fetch's wall-clock budget, shared by every hop and retry.

    Attributes:
        clock: Monotonic reading, injected so a timeout is provable without sleeping.
        started: Reading taken when the fetch began.
        limit_seconds: Budget the elapsed time must stay under.
    """

    clock: Callable[[], float]
    started: float
    limit_seconds: float

    def expired(self) -> bool:
        """Report whether the fetch has reached its time cap.

        Returns:
            True when the elapsed reading is at or past the limit. The comparison is inclusive so a
            fetch that lands exactly on 30 seconds is refused rather than returned.
        """
        return self.clock() - self.started >= self.limit_seconds


@dataclass(frozen=True, slots=True)
class _Attempt:
    """One HTTP attempt's status, headers and optionally its fully read body.

    Attributes:
        status: HTTP status code the transport returned.
        location: Raw `Location` header for a redirect, otherwise `None`.
        body: Fully read body for a success response, otherwise `None`. It is never a partial body.
        content_type: Lowercased media type without parameters, for a success response.
        charset: Charset parameter of the declared media type, or `None` when none was declared.
        headers: Lowercased response headers, used only for robots and content-type rules.
    """

    status: int
    location: str | None
    body: bytes | None
    content_type: str | None
    charset: str | None
    headers: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class _FetchedPage:
    """One response that passed every network safety gate.

    Attributes:
        locator: Final canonical locator, after any validated redirect.
        host: Lowercased host of that locator, used to look up the reviewed rights.
        body: Raw response bytes, at most the source byte cap.
        content_type: Allowed media type of the response.
        charset: Charset parameter of the declared media type, or `None` when none was declared.
        headers: Lowercased response headers.
        fetched_at: Timezone-aware retrieval instant.
    """

    locator: str
    host: str
    body: bytes
    content_type: str
    charset: str | None
    headers: Mapping[str, str]
    fetched_at: datetime


@dataclass(slots=True)
class _TextState:
    """Mutable state of one DOM walk.

    Attributes:
        truncated: True when the tree was too deeply nested to read whole, which makes the result
            metadata-only rather than a partial passage.
    """

    truncated: bool = False


@dataclass(frozen=True, slots=True)
class _Selection:
    """One selected main-content container and the boundary that produced it.

    Attributes:
        container: Selected main-content element, or `None` when nothing matched.
        heuristic: True when the generic list produced the container, so the caller marks the
            extraction heuristic instead of claiming the host's own documented boundary.
    """

    container: Tag | None
    heuristic: bool


class SafeHtmlExtractor:
    """Bounded `httpx` and BeautifulSoup implementation of the `ContentExtractor` port.

    The constructor narrows policy only: a caller may reduce the response cap, the timeout, the
    redirect hops or the retry count for a bounded run, but never widen them past the port's D-24
    ceilings. The host allowlist is exact and cannot be widened from here: it is the port's base
    composite set, the fixed `EXTRACTION_PAGE_HOSTS` whose rights and selectors this adapter
    reviews, and the one optional host admitted only by `allow_brave=True`, which a caller sets
    when the optional Brave key is configured.
    """

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        resolver: AddressResolver | None = None,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] | None = None,
        timeout_seconds: float = MAX_FETCH_SECONDS,
        max_source_bytes: int = MAX_SOURCE_BYTES,
        max_redirects: int = MAX_REDIRECTS,
        max_retries: int = MAX_TRANSIENT_RETRIES,
        allow_brave: bool = False,
        rights: Mapping[str, HostRights] | None = None,
    ) -> None:
        """Build an extractor whose bounds cannot exceed the port's limits.

        Args:
            transport: Optional `httpx` transport. Production omits it; tests inject
                `httpx.MockTransport`. No other client configuration can be supplied, so a caller
                cannot quietly enable redirect following, cookies or a proxy.
            resolver: Optional address resolver. Production resolves with `getaddrinfo`; tests
                inject a synthetic mapping. Every returned address is checked.
            clock: Monotonic clock used for the fetch budget. It must not move backwards.
            now: Current-time source for `fetched_at`. It must return a timezone-aware datetime.
                `None` uses `datetime.now(UTC)`.
            timeout_seconds: Per-fetch budget. It may be narrowed but not raised above
                `MAX_FETCH_SECONDS`.
            max_source_bytes: Per-source byte ceiling. It may be narrowed but not raised above
                `MAX_SOURCE_BYTES`.
            max_redirects: Redirect hops one fetch may follow. It may be narrowed but not raised
                above `MAX_REDIRECTS`.
            max_retries: Transient retries one fetch may make. It may be narrowed but not raised
                above `MAX_TRANSIENT_RETRIES`.
            allow_brave: Whether the optional `api.search.brave.com` host is admitted. The caller
                sets this only when the optional Brave key is configured.
            rights: Reviewed rights overrides for already-approved hosts. A key outside the
                allowlist is refused, so this cannot add a host; it exists so an operator or a test
                can mark a host metadata-only without editing the default table.

        Raises:
            ValueError: If a numeric bound is not a real number, is outside its allowed interval, a
                callable argument is not callable, or a rights override names a host outside the
                allowlist. Each case is a configuration defect, not a fetch outcome.
        """
        # Bounds may narrow a D-24 ceiling but never widen it; the helpers enforce the direction so
        # a configuration typo cannot turn a cap into an unbounded fetch.
        self._timeout_seconds = _bounded_seconds(
            timeout_seconds, ceiling=MAX_FETCH_SECONDS, name="timeout_seconds"
        )
        self._max_source_bytes = _bounded_int(
            max_source_bytes, ceiling=MAX_SOURCE_BYTES, name="max_source_bytes"
        )
        self._max_redirects = _bounded_int(
            max_redirects, ceiling=MAX_REDIRECTS, name="max_redirects", minimum=0
        )
        self._max_retries = _bounded_int(
            max_retries, ceiling=MAX_TRANSIENT_RETRIES, name="max_retries", minimum=0
        )
        # Callables are injected so a test can stay offline and a deadline can be proved without
        # sleeping; production receives the monotonic clock, the resolver and the UTC clock.
        if type(allow_brave) is not bool:
            raise ValueError("allow_brave is a boolean setting")
        if not callable(clock):
            raise ValueError("clock must be callable")
        if resolver is not None and not callable(resolver):
            raise ValueError("resolver must be callable")
        if now is not None and not callable(now):
            raise ValueError("now must be callable")
        self._transport = transport
        self._resolver: AddressResolver = resolver or _resolve_addresses
        self._clock = clock
        self._now: Callable[[], datetime] = now or (lambda: datetime.now(UTC))
        # The allowlist is assembled from fixed sets only. Rights may override an approved host but
        # cannot add one, so the optional Brave host is the sole conditional entry.
        optional: frozenset[str] = OPTIONAL_ALLOWED_HOSTS if allow_brave else frozenset()
        allowed: frozenset[str] = BASE_ALLOWED_HOSTS | EXTRACTION_PAGE_HOSTS | optional
        self._rights = _merge_rights(allowed, rights)

    @property
    def allowed_hosts(self) -> frozenset[str]:
        """Return the exact hosts this extractor may fetch.

        Returns:
            The exact set this extractor may fetch: the port's base composite hosts, the fixed
            extraction page hosts, and the optional Brave host when it was enabled.
        """
        return frozenset(self._rights)

    def extract(self, request: ExtractionRequest, /) -> ExtractedSource:
        """Fetch one approved locator and return its pinned metadata and exact spans.

        Args:
            request: Approved locator plus the application-issued snapshot identity, version and
                applicability.

        Returns:
            The pinned source, with exact text and spans when the page is readable and its rights
            permit a citation-only excerpt, otherwise a metadata-only result that states why.

        Raises:
            ValueError: If `request` is not an `ExtractionRequest`, which is a programmer error.
            ExtractionError: When no source can be pinned, with a closed `ExtractionRefusal` kind.
        """
        if type(request) is not ExtractionRequest:
            raise ValueError("an extractor accepts one ExtractionRequest")
        page = self._fetch(request.locator)
        return self._extract_page(request, page)

    def _fetch(self, locator: str) -> _FetchedPage:
        """Fetch one locator through every network safety gate.

        Args:
            locator: Untrusted public locator submitted by the caller.

        Returns:
            The one response that passed the scheme, host, address, redirect, size, time and media
            type gates, with its final canonical locator and retrieval time.

        Raises:
            ExtractionError: With a typed refusal for every gate failure.
            ValueError: If the injected `now` callable returns a naive datetime, which is a
                configuration defect.
        """
        # The deadline starts before the first gate so address resolution, redirects, retries and
        # body reads all spend the same 30-second fetch budget.
        started = self._clock()
        deadline = _Deadline(
            clock=self._clock, started=started, limit_seconds=self._timeout_seconds
        )
        current = self._validate_target(locator, field="locator")
        host = _host_of(current)
        hops = 0
        with self._client() as client:
            while True:
                attempt = self._send_with_retry(client, current, deadline)
                if attempt.status in REDIRECT_STATUSES:
                    # A redirect is a fresh destination: cap the chain, then run the full scheme,
                    # host and address gate again before the next request can exist.
                    if hops >= self._max_redirects:
                        raise ExtractionError(
                            ExtractionRefusal.REDIRECT_LIMIT,
                            REDIRECT_LIMIT_MESSAGE,
                            details={"field": "redirect", "limit": self._max_redirects},
                        )
                    location = attempt.location
                    if not location:
                        raise _invalid_locator("redirect")
                    hops += 1
                    try:
                        target = urljoin(current, location)
                    except ValueError as error:
                        raise _invalid_locator("redirect") from error
                    current = self._validate_target(target, field="redirect")
                    host = _host_of(current)
                    continue
                # Only a success response carries a body; a client or server error is reported as
                # a status refusal rather than parsed or quoted.
                # A 206 is a partial document, not a success; it is reported with the other
                # non-success statuses rather than cited as the whole source.
                if attempt.status == 206:
                    raise ExtractionError(
                        ExtractionRefusal.HTTP_STATUS,
                        HTTP_STATUS_MESSAGE,
                        details={"field": "status"},
                    )
                if not 200 <= attempt.status < 300:
                    raise ExtractionError(
                        ExtractionRefusal.HTTP_STATUS,
                        HTTP_STATUS_MESSAGE,
                        details={"field": "status"},
                    )
                if attempt.body is None or attempt.content_type is None:
                    raise ExtractionError(
                        ExtractionRefusal.TRANSPORT_FAILURE,
                        TRANSPORT_FAILURE_MESSAGE,
                        details={"field": "response"},
                    )
                # The retrieval instant is read only after the body passed every gate, so a
                # metadata-only or refused source cannot claim a successful capture time.
                fetched_at = self._now()
                if fetched_at.utcoffset() is None:
                    raise ValueError("the injected current-time source must carry a timezone")
                return _FetchedPage(
                    locator=current,
                    host=host,
                    body=attempt.body,
                    content_type=attempt.content_type,
                    charset=attempt.charset,
                    headers=attempt.headers,
                    fetched_at=fetched_at,
                )

    def _client(self) -> httpx.Client:
        """Build the one HTTP client configuration every fetch uses.

        Returns:
            A client that follows no redirect, reads no environment proxy or netrc file, holds no
            cookies between hops, offers no authentication and has a single sequential connection.
            The client's own headers are the fixed safe set, never a caller-supplied mapping.
        """
        return httpx.Client(
            transport=self._transport,
            follow_redirects=False,
            trust_env=False,
            cookies=None,
            headers=dict(REQUEST_HEADERS),
            timeout=httpx.Timeout(self._timeout_seconds),
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=0),
        )

    def _send_with_retry(
        self,
        client: httpx.Client,
        url: str,
        deadline: _Deadline,
    ) -> _Attempt:
        """Send one request, allowing exactly the configured transient retries.

        Args:
            client: Configured client for this fetch.
            url: Canonical, already validated locator.
            deadline: Budget shared by every attempt of this fetch.

        Returns:
            The first non-retryable attempt. A redirect, a success or a permanent error is returned
            to the caller; only a transient status or a transport failure is retried.

        Raises:
            ExtractionError: With `TIMEOUT` when the budget is exhausted, or `TRANSPORT_FAILURE`
                when a connection failure survives the retry.
        """
        retries = 0
        # The loop is the whole transient policy: one deadline gate, then at most the configured
        # repeats for a timeout, a transport failure or a 502/503/504 status.
        while True:
            if deadline.expired():
                raise ExtractionError(
                    ExtractionRefusal.TIMEOUT,
                    TIMEOUT_MESSAGE,
                    details={"field": "fetch", "limit": int(self._timeout_seconds)},
                )
            try:
                attempt = self._attempt(client, url, deadline)
            except httpx.TimeoutException as error:
                # A timeout is retried only while the shared budget still has room; after that the
                # source is reported unavailable rather than held for another full timeout.
                if retries < self._max_retries and not deadline.expired():
                    retries += 1
                    continue
                raise ExtractionError(
                    ExtractionRefusal.TIMEOUT,
                    TIMEOUT_MESSAGE,
                    details={"field": "fetch", "limit": int(self._timeout_seconds)},
                ) from error
            except httpx.HTTPError as error:
                # Connection, protocol and decoding failures share the one retry. A policy refusal
                # is an ExtractionError, not an HTTPError, so it never reaches this branch.
                if retries < self._max_retries and not deadline.expired():
                    retries += 1
                    continue
                raise ExtractionError(
                    ExtractionRefusal.TRANSPORT_FAILURE,
                    TRANSPORT_FAILURE_MESSAGE,
                    details={"field": "locator"},
                ) from error
            finally:
                # A response may set a cookie even though the request sent none; clearing after
                # every attempt keeps a retry or a redirect from inheriting it.
                client.cookies.clear()
            if (
                attempt.status in RETRYABLE_STATUSES
                and retries < self._max_retries
                and not deadline.expired()
            ):
                retries += 1
                continue
            # A redirect, a success and every permanent status leave here exactly once; only the
            # retryable statuses above loop.
            return attempt

    def _attempt(self, client: httpx.Client, url: str, deadline: _Deadline) -> _Attempt:
        """Read one response against the media-type, byte and time gates.

        Args:
            client: Configured client for this fetch.
            url: Canonical, already validated locator.
            deadline: Budget checked before, during and after the body read.

        Returns:
            The attempt's status and, for a success, its fully read body and media type. A redirect
            returns its `Location` without reading a body; an error status returns no body either.

        Raises:
            ExtractionError: With `UNSUPPORTED_CONTENT_TYPE` before a body is read, `TOO_LARGE`
                when the declared or actual size exceeds the cap, or `TIMEOUT` when the budget is
                reached mid-read.
        """
        with client.stream("GET", url) as response:
            status = response.status_code
            headers = {name.lower(): value for name, value in response.headers.items()}
            # Status decides whether a body may exist at all. A redirect or an error returns now,
            # so no response body is read for a destination that will not become a source.
            if status in REDIRECT_STATUSES:
                return _Attempt(
                    status=status,
                    location=headers.get("location"),
                    body=None,
                    content_type=None,
                    charset=None,
                    headers=headers,
                )
            if not 200 <= status < 300:
                return _Attempt(
                    status=status,
                    location=None,
                    body=None,
                    content_type=None,
                    charset=None,
                    headers=headers,
                )
            if status == 206:
                # A partial response is a partial document. Refuse it rather than cite a slice the
                # source did not present as the whole resource.
                return _Attempt(
                    status=status,
                    location=None,
                    body=None,
                    content_type=None,
                    charset=None,
                    headers=headers,
                )
            raw_content_type = headers.get("content-type")
            content_type = _media_type(raw_content_type)
            charset = _charset(raw_content_type) if raw_content_type is not None else None
            # The media type is checked from headers, before the body is touched: an unexpected
            # type cannot become a text guess.
            if content_type not in ALLOWED_CONTENT_TYPES:
                raise ExtractionError(
                    ExtractionRefusal.UNSUPPORTED_CONTENT_TYPE,
                    UNSUPPORTED_CONTENT_TYPE_MESSAGE,
                    details={"field": "content-type"},
                )
            declared_length = _declared_length(headers.get("content-length"))
            # A declared oversize body is refused before a byte is read; a lying or missing length
            # is still caught by the streaming counter below.
            if declared_length is not None and declared_length > self._max_source_bytes:
                raise self._too_large()
            body = bytearray()
            for chunk in response.iter_bytes():
                # The clock is checked before every chunk so a slow trickle cannot outlive the
                # budget while each individual read still looks healthy.
                if deadline.expired():
                    raise self._timeout()
                # Check before extending so a single oversized chunk never allocates past the cap.
                if len(body) + len(chunk) > self._max_source_bytes:
                    raise self._too_large()
                body.extend(chunk)
            if deadline.expired():
                raise self._timeout()
            return _Attempt(
                status=status,
                location=None,
                body=bytes(body),
                content_type=content_type,
                charset=charset,
                headers=headers,
            )

    def _validate_target(self, locator: str, *, field: str) -> str:
        """Apply the scheme, host and resolved-address gates to one destination.

        Args:
            locator: Submitted locator or one redirect target.
            field: `locator` for the first hop, `redirect` for every later hop, so a refusal says
                which rule failed without carrying the destination.

        Returns:
            The canonical https locator, with lowercase scheme and host and no fragment.

        Raises:
            ExtractionError: With `UNSUPPORTED_SCHEME`, `HOST_NOT_ALLOWED`, `INVALID_LOCATOR` or
                `UNSAFE_ADDRESS`; every one is raised before the destination is requested.
        """
        candidate = locator.strip()
        # Gate order is scheme, canonical shape, exact host, resolver, address. Every refusal here
        # happens before the transport is asked for the destination.
        try:
            parts = urlsplit(candidate)
        except ValueError as error:
            raise _invalid_locator(field) from error
        if parts.scheme.lower() != "https":
            raise ExtractionError(
                ExtractionRefusal.UNSUPPORTED_SCHEME,
                UNSUPPORTED_SCHEME_MESSAGE,
                details={"field": field},
            )
        try:
            canonical = canonical_locator(candidate)
        except SourceAcquisitionError as error:
            raise _invalid_locator(field) from error
        canonical_parts = urlsplit(canonical)
        host = canonical_parts.hostname
        if host is None:
            raise _invalid_locator(field)
        # Exact membership, never a suffix: a subdomain is a different host and is refused.
        if host not in self._rights:
            raise ExtractionError(
                ExtractionRefusal.HOST_NOT_ALLOWED,
                HOST_NOT_ALLOWED_MESSAGE,
                details={"field": field},
            )
        try:
            port = canonical_parts.port
        except ValueError as error:
            raise _invalid_locator(field) from error
        if port == 0:
            # Port zero is not a fetchable HTTPS endpoint; resolving it as 443 would check one
            # destination while the request named another.
            raise _invalid_locator(field)
        resolved_port = 443 if port is None else port
        try:
            addresses = tuple(self._resolver(host, resolved_port))
        except OSError as error:
            raise ExtractionError(
                ExtractionRefusal.TRANSPORT_FAILURE,
                TRANSPORT_FAILURE_MESSAGE,
                details={"field": field},
            ) from error
        # Resolution is pre-flight: every answer must be public before the transport resolves the
        # name again and opens the connection.
        _require_public_addresses(addresses, field=field)
        return canonical

    def _extract_page(self, request: ExtractionRequest, page: _FetchedPage) -> ExtractedSource:
        """Turn one fetched page into a pinned source or a metadata-only result.

        Args:
            request: Caller's snapshot identity, version and applicability.
            page: Response that passed every network gate.

        Returns:
            A full or heuristic extraction with exact spans, or a metadata-only extraction that
            states why no excerpt exists.

        Raises:
            ExtractionError: With `UNDECODABLE` when the bytes are not valid in their charset, or
                `TOO_LARGE` when the extracted text exceeds the byte cap.
        """
        rights = self._rights[page.host]
        text = _decode_body(page.body, page.charset)
        # Parsing is the first place untrusted markup is interpreted. A parser rejection or a
        # recursion failure becomes metadata-only; it never escapes as a partial document.
        try:
            soup = BeautifulSoup(text, "html.parser")
        except ParserRejectedMarkup, RecursionError, ValueError:
            if rights.reuse is PassageReuse.METADATA_ONLY:
                return self._metadata_only(
                    request,
                    page,
                    rights,
                    reason=ExtractionReason.RIGHTS_METADATA_ONLY,
                    access=SourceAccessState.AVAILABLE,
                )
            return self._metadata_only(
                request,
                page,
                rights,
                reason=ExtractionReason.MALFORMED_HTML,
                access=SourceAccessState.UNAVAILABLE,
            )
        if rights.reuse is PassageReuse.METADATA_ONLY:
            # Rights win over content: the page may be readable, but no excerpt may exist.
            return self._metadata_only(
                request,
                page,
                rights,
                reason=ExtractionReason.RIGHTS_METADATA_ONLY,
                access=SourceAccessState.AVAILABLE,
                soup=soup,
            )
        if _robots_forbidden(soup, page.headers):
            # A publisher that asked not to be indexed or excerpted is treated as uncertain rights.
            return self._metadata_only(
                request,
                page,
                rights,
                reason=ExtractionReason.ROBOTS_NO_SNIPPET,
                access=SourceAccessState.AVAILABLE,
                soup=soup,
            )
        title = _source_title(soup)
        if title is None:
            # Without a title the metadata cannot identify a citable version honestly.
            return self._metadata_only(
                request,
                page,
                rights,
                reason=ExtractionReason.NO_TITLE,
                access=SourceAccessState.UNAVAILABLE,
                soup=soup,
            )
        selection = _select_container(soup, rights.profile)
        container = selection.container
        if container is None:
            # A per-host profile falls through to the generic guess only when it is listed in
            # `HEURISTIC_FALLBACK_PROFILES`, and that result is marked heuristic; every other
            # profile is metadata-only here rather than quoting an inferred boundary.
            return self._metadata_only(
                request,
                page,
                rights,
                reason=ExtractionReason.NO_MAIN_CONTENT,
                access=SourceAccessState.UNAVAILABLE,
                soup=soup,
                title=title,
            )
        _prune(container)
        try:
            body_text, truncated = _main_text(container)
        except RecursionError:
            # The depth guard normally prevents this; the exception path keeps a hostile tree from
            # becoming a partial citation if the parser's own recursion limit is reached first.
            return self._metadata_only(
                request,
                page,
                rights,
                reason=ExtractionReason.MALFORMED_HTML,
                access=SourceAccessState.UNAVAILABLE,
                soup=soup,
                title=title,
            )
        if truncated:
            # A partial DOM walk is a partial page, so it is refused rather than quoted.
            return self._metadata_only(
                request,
                page,
                rights,
                reason=ExtractionReason.MALFORMED_HTML,
                access=SourceAccessState.UNAVAILABLE,
                soup=soup,
                title=title,
            )
        if not body_text:
            # The selector matched but every child was chrome; there is no passage to cite.
            return self._metadata_only(
                request,
                page,
                rights,
                reason=ExtractionReason.NO_MAIN_CONTENT,
                access=SourceAccessState.UNAVAILABLE,
                soup=soup,
                title=title,
            )
        if len(body_text.encode("utf-8")) > self._max_source_bytes:
            # The byte cap is measured again on the extracted text, because decoding a legacy
            # charset can produce more UTF-8 bytes than the response carried.
            raise self._too_large()
        spans, spans_complete = _paragraph_spans(body_text, request.snapshot_id)
        if not spans:
            # No paragraph boundary exists, so there is nothing a citation could quote.
            return self._metadata_only(
                request,
                page,
                rights,
                reason=ExtractionReason.NO_MAIN_CONTENT,
                access=SourceAccessState.UNAVAILABLE,
                soup=soup,
                title=title,
            )
        heuristic = rights.profile is SelectorProfile.GENERIC or selection.heuristic
        # One reason is recorded: a span limit outranks the generic marker because the caller must
        # know the span set is short, while `mode` still reports the heuristic boundary.
        if not spans_complete:
            reason: ExtractionReason | None = ExtractionReason.SPAN_LIMIT
        elif heuristic:
            reason = ExtractionReason.GENERIC_FALLBACK
        else:
            reason = None
        snapshot = SourceSnapshot(
            id=request.snapshot_id,
            version=request.version,
            kind=SOURCE_KIND,
            title=title,
            publisher=rights.publisher,
            locator=page.locator,
            access_state=SourceAccessState.AVAILABLE,
            reuse_policy=SourceReusePolicy.PERMITTED,
            extraction_status=HEURISTIC_STATUS if heuristic else EXTRACTED_STATUS,
            content_hash=content_hash_of(body_text),
            fetched_at=page.fetched_at,
            applicability=request.applicability,
            visibility=SourceVisibility.SHARED,
        )
        return ExtractedSource(
            snapshot=snapshot,
            text=body_text,
            spans=spans,
            reuse=rights.reuse,
            licence=rights.licence,
            attribution=_attribution(title, rights),
            mode=ExtractionMode.HEURISTIC if heuristic else ExtractionMode.FULL,
            reason=reason,
            spans_complete=spans_complete,
        )

    def _metadata_only(
        self,
        request: ExtractionRequest,
        page: _FetchedPage,
        rights: HostRights,
        *,
        reason: ExtractionReason,
        access: SourceAccessState,
        title: str | None = None,
        soup: BeautifulSoup | None = None,
    ) -> ExtractedSource:
        """Build a metadata-only result that carries provenance and no excerpt.

        Args:
            request: Caller's snapshot identity, version and applicability.
            page: Fetched response whose bytes the content hash describes.
            rights: Reviewed publisher and licence of the host.
            reason: Closed reason no excerpt exists.
            access: Whether the page content could be read at all.
            title: Title already extracted from the page, when one is available.
            soup: Parsed document used to recover a title when none was passed.

        Returns:
            A `SourceSnapshot` with metadata-only reuse and an `ExtractedSource` holding no text
            and no span.
        """
        actual_title = title
        if actual_title is None and soup is not None:
            actual_title = _source_title(soup)
        if actual_title is None:
            # The publisher is a real value from the reviewed rights table, not a title invented
            # from the URL; the reason records that the page title was unavailable.
            actual_title = rights.publisher
        snapshot = SourceSnapshot(
            id=request.snapshot_id,
            version=request.version,
            kind=SOURCE_KIND,
            title=actual_title,
            publisher=rights.publisher,
            locator=page.locator,
            access_state=access,
            reuse_policy=SourceReusePolicy.METADATA_ONLY,
            extraction_status=METADATA_ONLY_STATUS,
            content_hash=raw_content_hash(page.body),
            fetched_at=page.fetched_at,
            applicability=request.applicability,
            visibility=SourceVisibility.SHARED,
        )
        return ExtractedSource(
            snapshot=snapshot,
            text=None,
            spans=(),
            reuse=PassageReuse.METADATA_ONLY,
            licence=rights.licence,
            attribution=_attribution(actual_title, rights),
            mode=ExtractionMode.METADATA_ONLY,
            reason=reason,
        )

    def _too_large(self) -> ExtractionError:
        """Build the refusal for a response over this extractor's byte ceiling.

        Returns:
            The typed refusal, carrying the effective limit and no page content.
        """
        return ExtractionError(
            ExtractionRefusal.TOO_LARGE,
            TOO_LARGE_MESSAGE,
            details={"field": "source", "limit": self._max_source_bytes},
        )

    def _timeout(self) -> ExtractionError:
        """Build the refusal for a fetch that reached this extractor's time ceiling.

        Returns:
            The typed refusal, carrying the effective limit and no page content.
        """
        return ExtractionError(
            ExtractionRefusal.TIMEOUT,
            TIMEOUT_MESSAGE,
            details={"field": "fetch", "limit": int(self._timeout_seconds)},
        )


def _bounded_seconds(value: object, *, ceiling: float, name: str) -> float:
    """Validate a positive time bound that may only narrow a port ceiling.

    Args:
        value: Candidate value in seconds.
        ceiling: Largest value the port permits.
        name: Configuration field name for the programmer-error message.

    Returns:
        The value as a float.

    Raises:
        ValueError: If the value is a boolean, not a real number, not positive, or above `ceiling`.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a real number of seconds")
    numeric = float(value)
    if numeric <= 0 or numeric > ceiling:
        raise ValueError(f"{name} must be positive and no greater than {ceiling:g}")
    return numeric


def _bounded_int(
    value: object,
    *,
    ceiling: int,
    name: str,
    minimum: int = 1,
) -> int:
    """Validate an integer bound that may only narrow a port ceiling.

    Args:
        value: Candidate value.
        ceiling: Largest value the port permits.
        name: Configuration field name for the programmer-error message.
        minimum: Smallest permitted value; zero for redirect hops and retries.

    Returns:
        The validated integer.

    Raises:
        ValueError: If the value is a boolean, not an integer, or outside `minimum..ceiling`.
    """
    if type(value) is not int:
        raise ValueError(f"{name} must be an integer")
    if value < minimum or value > ceiling:
        raise ValueError(f"{name} must be between {minimum} and {ceiling}")
    return value


def _merge_rights(
    allowed: frozenset[str],
    overrides: Mapping[str, HostRights] | None,
) -> Mapping[str, HostRights]:
    """Build the immutable host-rights table an extractor will use.

    Args:
        allowed: Exact hosts the extractor may fetch.
        overrides: Optional reviewed rights for already-approved hosts; `None` keeps the defaults.

    Returns:
        A mapping covering every allowed host exactly, in sorted host order so a diagnostic list is
        reproducible.

    Raises:
        ValueError: If an override names a host outside the allowlist, is not a `HostRights`, or an
            allowed host has no rights record. A host without reviewed rights must never be fetched
            by borrowing another host's licence.
    """
    merged = dict(DEFAULT_HOST_RIGHTS)
    # Overrides may only replace an approved host's rights; they cannot introduce a host that the
    # exact allowlist did not admit.
    for host, rights in (overrides or {}).items():
        if host not in allowed:
            raise ValueError("rights cannot be overridden for a host outside the allowlist")
        if type(rights) is not HostRights:
            raise ValueError("a rights override is one HostRights value")
        merged[host] = rights
    missing = allowed.difference(merged)
    if missing:
        raise ValueError("every allowed host needs reviewed rights")
    # Sorted keys make a diagnostic or documentation rendering reproducible.
    return MappingProxyType({host: merged[host] for host in sorted(allowed)})


def _resolve_addresses(host: str, port: int) -> tuple[str, ...]:
    """Resolve one host to its textual IP addresses before a request is made.

    Args:
        host: Lowercased host of a canonical locator.
        port: Port the locator names, 443 when it names none.

    Returns:
        The unique addresses the system resolver returned, in resolver order.

    Raises:
        OSError: When the resolver cannot answer. The caller maps it to a typed transport failure.
    """
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses: list[str] = []
    for info in infos:
        address = info[4][0]
        if not isinstance(address, str):
            continue
        if address not in addresses:
            addresses.append(address)
    return tuple(addresses)


def _require_public_addresses(addresses: Sequence[str], *, field: str) -> None:
    """Refuse a destination unless every resolved address is public unicast.

    Args:
        addresses: Textual addresses the resolver returned.
        field: `locator` or `redirect`, for the refusal's allowlisted detail.

    Raises:
        ExtractionError: With `UNSAFE_ADDRESS` when the list is empty, an entry does not parse as
            an IP address, or an address is multicast, non-global or a named metadata endpoint. A
            single unsafe answer refuses the destination, even when another answer is public.
    """
    if not addresses:
        # An empty answer proves nothing, so it is refused rather than treated as a resolution.
        raise _unsafe_address(field)
    for raw in addresses:
        try:
            address = ipaddress.ip_address(raw)
        except ValueError as error:
            raise _unsafe_address(field) from error
        # Every answer must be public. One private answer is enough to refuse the destination.
        if _is_unsafe_address(address):
            raise _unsafe_address(field)


def _is_unsafe_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Classify one parsed address as public unicast or unsafe.

    Args:
        address: Parsed IPv4 or IPv6 address from the resolver.

    Returns:
        True for multicast, non-global or named metadata addresses. An IPv6 address that embeds an
        IPv4 destination through the IPv4-mapped or NAT64 form is classified by that embedded
        address, so a translated loopback or metadata endpoint cannot pass as global.
    """
    if address.is_multicast or not address.is_global:
        return True
    if str(address) in METADATA_ADDRESSES:
        return True
    if isinstance(address, ipaddress.IPv6Address):
        # An IPv4 destination can be represented inside an IPv6 address; classify the embedded
        # address so a translated loopback or metadata endpoint cannot look globally routable.
        if address.ipv4_mapped is not None:
            return _is_unsafe_address(address.ipv4_mapped)
        if address in NAT64_PREFIX:
            return _is_unsafe_address(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
    return False


def _unsafe_address(field: str) -> ExtractionError:
    """Build the refusal for a destination that is not public internet space.

    Args:
        field: `locator` or `redirect`.

    Returns:
        The typed refusal with the rule's safe message.
    """
    return ExtractionError(
        ExtractionRefusal.UNSAFE_ADDRESS,
        UNSAFE_ADDRESS_MESSAGE,
        details={"field": field},
    )


def _invalid_locator(field: str) -> ExtractionError:
    """Build the refusal for a malformed locator or redirect target.

    Args:
        field: `locator` or `redirect`.

    Returns:
        The typed refusal with the rule's safe message.
    """
    return ExtractionError(
        ExtractionRefusal.INVALID_LOCATOR,
        INVALID_LOCATOR_MESSAGE,
        details={"field": field},
    )


def _host_of(locator: str) -> str:
    """Return the host of an already canonical locator.

    Args:
        locator: Canonical https locator.

    Returns:
        The lowercased host.

    Raises:
        ValueError: If the locator has no host, which would be a defect in the gate that produced
            it.
    """
    host = urlsplit(locator).hostname
    if host is None:
        raise ValueError("a canonical locator names a host")
    return host


def _media_type(value: str | None) -> str | None:
    """Reduce a `Content-Type` header to its lowercased media type.

    Args:
        value: Header value, or `None` when the response declared none.

    Returns:
        The media type without parameters, or `None` when the header was absent or empty.
    """
    if value is None:
        return None
    media_type = value.split(";", 1)[0].strip().lower()
    return media_type or None


def _declared_length(value: str | None) -> int | None:
    """Read a usable `Content-Length` declaration.

    Args:
        value: Header value, or `None` when the response declared none.

    Returns:
        The non-negative declared length, or `None` when the header is absent, malformed or
        negative. A missing declaration is not a reason to trust the body; the streaming cap still
        applies.
    """
    if value is None:
        return None
    try:
        length = int(value.strip())
    except ValueError:
        return None
    return length if length >= 0 else None


def _decode_body(body: bytes, charset: str | None) -> str:
    """Decode one response body strictly in its declared charset and normalise its line endings.

    Args:
        body: Raw response bytes, already within the byte cap.
        charset: Charset parameter the response declared, or `None` when it declared none; UTF-8 is
            the fallback for an undeclared charset.

    Returns:
        The decoded text with LF line endings, ready to be the offset space of every span. A UTF-8
        byte-order mark is removed because it is an encoding marker, not document text.

    Raises:
        ExtractionError: With `UNDECODABLE` when the charset is unknown or the bytes are not valid
            in it. A replacement character would fabricate text, so decoding never uses a lossy
            error handler.
    """
    selected = charset or "utf-8"
    try:
        decoded = body.decode(selected, errors="strict")
    except (LookupError, UnicodeDecodeError) as error:
        # Strict decoding is deliberate: a replacement character would be engine-authored text
        # inside a source quote.
        raise ExtractionError(
            ExtractionRefusal.UNDECODABLE,
            UNDECODABLE_MESSAGE,
            details={"field": "body"},
        ) from error
    return normalise_source_text(decoded.removeprefix("\ufeff"))


def _charset(header_value: str) -> str | None:
    """Read the charset parameter of a media type.

    Args:
        header_value: Raw `Content-Type` header value.

    Returns:
        The declared charset, or `None` when the header declares none.
    """
    match = _CHARSET_PATTERN.search(header_value)
    return match.group(1) if match is not None else None


def _robots_forbidden(soup: BeautifulSoup, headers: Mapping[str, str]) -> bool:
    """Report whether a page or response refuses indexing, archiving or a snippet.

    Args:
        soup: Parsed document whose `robots` and `googlebot` meta tags are read.
        headers: Lowercased response headers, whose `x-robots-tag` is read as well.

    Returns:
        True when any directive forbids indexing, archiving or a snippet. The page is then metadata
        only, because a publisher that asked not to be excerpted is an uncertain-rights source.
    """
    directives: set[str] = set()
    for meta in soup.find_all("meta"):
        name = meta.get("name")
        if isinstance(name, str) and name.lower() in {"robots", "googlebot"}:
            content = meta.get("content")
            if isinstance(content, str):
                directives.update(_directive_tokens(content))
    header = headers.get("x-robots-tag")
    if header:
        directives.update(_directive_tokens(header))
    return bool(directives & ROBOTS_FORBIDDEN)


def _directive_tokens(value: str) -> tuple[str, ...]:
    """Split a robots directive list into lowercased tokens.

    Args:
        value: `content` of a robots meta tag or an `X-Robots-Tag` header.

    Returns:
        The non-empty tokens, with parameters such as `max-snippet:-1` left as one token so they
        cannot accidentally match a forbidden directive.
    """
    return tuple(token for token in _ROBOTS_SPLIT.split(value.lower()) if token)


def _source_title(soup: BeautifulSoup) -> str | None:
    """Read the best available human-readable title from a document.

    Args:
        soup: Parsed document.

    Returns:
        A whitespace-normalised title, or `None` when the page offers no usable heading, Open Graph
        title or `title` element. A missing title makes the result metadata-only rather than
        inventing a name from a URL.
    """
    for selector in ("main h1", "article h1", "h1"):
        heading = soup.select_one(selector)
        if heading is not None:
            title = _clean_text(heading.get_text(" ", strip=True))
            if title:
                return title
    # A page may omit a visible heading; the Open Graph title is still publisher metadata and is
    # preferred over the browser title, which often carries a site suffix.
    for attribute in ("property", "name"):
        meta = soup.find("meta", attrs={attribute: "og:title"})
        if meta is not None:
            content = meta.get("content")
            if isinstance(content, str):
                title = _clean_text(content)
                if title:
                    return title
    title_tag = soup.find("title")
    if title_tag is not None:
        title = _clean_text(title_tag.get_text(" ", strip=True))
        if title:
            return title
    return None


def _select_container(soup: BeautifulSoup, profile: SelectorProfile) -> _Selection:
    """Select the main-content container for one host profile.

    Args:
        soup: Parsed document.
        profile: Selector family of the host.

    Returns:
        The first matching container in the profile's fixed selector order together with whether the
        generic list produced it. A missing match selects nothing for a per-host profile, so the
        caller reports metadata-only; only a profile in `HEURISTIC_FALLBACK_PROFILES` may use the
        generic list, and that selection is marked heuristic.
    """
    for selector in PROFILE_SELECTORS[profile]:
        container = soup.select_one(selector)
        if container is not None:
            return _Selection(container=container, heuristic=False)
    if profile in HEURISTIC_FALLBACK_PROFILES:
        for selector in PROFILE_SELECTORS[SelectorProfile.GENERIC]:
            container = soup.select_one(selector)
            if container is not None:
                return _Selection(container=container, heuristic=True)
    return _Selection(container=None, heuristic=False)


def _prune(container: Tag) -> None:
    """Remove code, page chrome and boilerplate from a selected container.

    Args:
        container: Main-content container selected for the host.

    Notes:
        Each removal list is reversed before `decompose` so a child is removed before an ancestor
        that would otherwise leave a stale entry in the list.
    """
    for tag in reversed(container.find_all(tuple(PRUNE_TAGS))):
        tag.decompose()
    # Comments, declarations and doctypes are not displayed text, so they are removed before the
    # text walk rather than becoming a quote.
    for node in list(container.find_all(string=True)):
        if isinstance(node, (Comment, Declaration, Doctype, ProcessingInstruction)):
            node.extract()
    for tag in reversed(container.find_all(True)):
        if _is_boilerplate(tag):
            tag.decompose()


def _is_boilerplate(tag: Tag) -> bool:
    """Report whether a tag describes page chrome rather than article content.

    Args:
        tag: Element inside the selected container.

    Returns:
        True for a navigation or complementary ARIA role, a hidden element, an inline
        `display:none`, or an exact class/id token from the boilerplate vocabulary. Matching whole
        tokens keeps a content class such as `navigation-concepts` from being removed.
    """
    if tag.has_attr("hidden"):
        return True
    role = tag.get("role")
    if isinstance(role, str) and role.lower() in BOILERPLATE_ROLES:
        return True
    style = tag.get("style")
    if isinstance(style, str) and "display:none" in style.replace(" ", "").lower():
        return True
    for attribute in ("class", "id"):
        value = tag.get(attribute)
        tokens = _attribute_tokens(value)
        if tokens & BOILERPLATE_TOKENS:
            return True
    return False


def _attribute_tokens(value: object) -> frozenset[str]:
    """Turn a class or id attribute into comparable lowercase tokens.

    Args:
        value: Attribute value BeautifulSoup returned, usually a list for `class` and a string for
            `id`, or `None` when the attribute is absent.

    Returns:
        The exact lowercase tokens of the attribute, empty for an absent or non-text value.
    """
    if isinstance(value, list):
        # BeautifulSoup returns an untyped list for a multi-valued class attribute; the cast is the
        # boundary that turns each entry into an object this helper may stringify.
        items = cast("list[object]", value)
        raw = " ".join(str(part) for part in items)
    elif isinstance(value, str):
        raw = value
    else:
        return frozenset()
    return frozenset(token for token in _TOKEN_SPLIT.split(raw.lower()) if token)


def _main_text(container: Tag) -> tuple[str, bool]:
    """Collect deterministic paragraph text from one selected container.

    Args:
        container: Pruned main-content container.

    Returns:
        The text with one paragraph per block and a blank line between blocks, plus whether the DOM
        walk was truncated at `MAX_DOM_DEPTH`. A truncated walk is metadata-only, because a partial
        page must not become a partial passage.
    """
    parts: list[str] = []
    state = _TextState()
    _walk(container, parts, 0, state)
    # The walk inserts blank-line markers around block tags. Splitting on the marker and collapsing
    # whitespace inside each block is what makes the text deterministic across equivalent markup.
    blocks: list[str] = []
    for block in "".join(parts).split("\n\n"):
        cleaned = _clean_text(block)
        if cleaned:
            blocks.append(cleaned)
    return "\n\n".join(blocks), state.truncated


def _walk(node: Tag | NavigableString, parts: list[str], depth: int, state: _TextState) -> None:
    """Walk one DOM node, appending text and block separators.

    Args:
        node: Current element or text node.
        parts: Accumulated text fragments.
        depth: Nesting depth of `node`.
        state: Shared walk state that records a truncation.

    Notes:
        Text nodes are appended as they are; block tags add a blank-line boundary around their
        children, and `br` adds a single line break. Comments and parser instructions are ignored so
        no non-displayed text can become a citation.
    """
    if state.truncated:
        return
    if depth > MAX_DOM_DEPTH:
        # The bound turns a hostile nesting depth into an explicit metadata-only reason instead of
        # a RecursionError or a silently partial document.
        state.truncated = True
        return
    if isinstance(node, (Comment, Declaration, Doctype, ProcessingInstruction)):
        return
    if isinstance(node, NavigableString):
        parts.append(str(node))
        return
    name = (node.name or "").lower()
    # The container was chosen by the profile's selector, so it is never re-classified as chrome;
    # its descendants still are. A `main class="content-header"` would otherwise delete itself.
    if name in PRUNE_TAGS or (depth > 0 and _is_boilerplate(node)):
        return
    if name == "br":
        parts.append("\n")
        return
    block = name in BLOCK_TAGS
    if block:
        parts.append("\n\n")
    for child in node.children:
        if isinstance(child, (Tag, NavigableString)):
            _walk(child, parts, depth + 1, state)
    if block:
        parts.append("\n\n")


def _clean_text(value: str) -> str:
    """Collapse every whitespace run in one block to one space.

    Args:
        value: Raw text of a paragraph, heading, list item or table cell.

    Returns:
        The stripped, single-spaced text. The deterministic form makes the extracted text and every
        span a function of the markup alone.
    """
    return " ".join(value.split())


def _paragraph_spans(
    text: str,
    snapshot_id: str,
    *,
    limit: int = MAX_SPANS_PER_SOURCE,
) -> tuple[tuple[SourceSpan, ...], bool]:
    """Build one exact `SourceSpan` per paragraph, up to the span budget.

    Args:
        text: Normalised extracted text, whose paragraphs are separated by a blank line.
        snapshot_id: Application-issued `source:<uuid7>` identifier every span names.
        limit: Most spans to pin.

    Returns:
        The spans in text order and whether the whole paragraph list fit. When it did not, the
        returned spans are still exact slices and the caller records the explicit span limit; a
        truncated list is never presented as complete.

    Raises:
        ValueError: If a paragraph cannot be located in `text`, which would mean the text and its
            own separator disagree.
    """
    spans: list[SourceSpan] = []
    cursor = 0
    for block in text.split("\n\n"):
        # `cursor` keeps the search monotonic, so two identical paragraphs in different positions
        # still receive their own exact window rather than the first one twice.
        start = text.find(block, cursor)
        if start < 0:
            raise ValueError("every extracted paragraph is present in the extracted text")
        end = start + len(block)
        # Once the budget is reached, the text stays whole but the span set is explicitly short.
        if len(spans) >= limit:
            return tuple(spans), False
        spans.append(
            SourceSpan.build(
                snapshot_id=snapshot_id,
                normalised_text=text,
                start=start,
                end=end,
                index_state=SPAN_INDEX_STATE,
                locator=f"chars={start}-{end}",
            )
        )
        cursor = end
    return tuple(spans), True


def _attribution(title: str, rights: HostRights) -> str:
    """Build the attribution line stored beside a snapshot.

    Args:
        title: Human-readable source title.
        rights: Reviewed publisher and licence of the host.

    Returns:
        A one-line attribution naming the title, publisher and licence, safe to show with a
        citation. It contains no page text beyond the title.
    """
    return f"{title} — {rights.publisher} ({rights.licence})"
