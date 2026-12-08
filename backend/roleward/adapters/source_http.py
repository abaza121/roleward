"""Operational https job-source acquisition over an injected transport and address resolver.

This is the milestone's live counterpart of `FixtureSourceAcquisition` (B5.05, Engine Spec
section 4.2 `ingest_source`, T23; PRD US-02). It implements the same `SourceAcquisition` port, so a
learner's job-advert URL becomes a source through the intake route that already exists: no route, no
refusal kind, no port contract and no second fetch path is added here. Everything about *what* may
be fetched — https only, no credentials in a locator, public destinations only, the 128 KiB text
ceiling — is called from the port rather than restated, so this adapter and the fixture adapter
inherit exactly the same policy.

Gate order (each step happens before the next)
----------------------------------------------
1. `require_public_destination(locator)` on the submitted locator — the T23 gate, before any client
   exists.
2. `require_public_destination(target)` on **every** redirect target, before that hop is fetched.
3. Pre-flight resolution: every address the injected resolver returns for the hop's host is checked
   with the port's `is_public_destination`. A name is never trusted because it looks public; one
   loopback, private, link-local, shared, unspecified, multicast, documentation or metadata answer
   refuses the hop. Resolution is injected so the default suite resolves nothing.
4. One bounded exchange: a per-request timeout, a shared wall-clock budget for the whole chain, an
   `Accept-Encoding: identity` request (so no compressed body is inflated), a media-type allowlist
   checked from the headers *before* a body byte is read, and a streaming byte counter that refuses
   rather than truncates.

What this adapter refuses to be
-------------------------------
There is no cookie jar (`cookies=None`, and the jar is cleared after every exchange so a
`Set-Cookie` cannot reach the next hop), no `Authorization`, `Cookie` or `Referer` header, no
credential in a redirect target, no proxy or netrc file from the environment (`trust_env=False`), no
TLS verification override, no script or JavaScript execution, no DOM and no attribute
interpretation, no cache, no retry loop and no second attempt of any kind. A refusal is one typed
`SourceAcquisitionError` with a closed `AcquisitionRefusal` kind, the safe text of the rule it
broke, and at most D-06's `field` and `limit` details — never the locator, a host, a redirect
target or fetched text.

Untrusted output
----------------
A fetched page is data (T09, ADR-004 D-06). The body is decoded as UTF-8 with replacement — a
declared charset is untrusted metadata, and replacement keeps one decoding rule — then normalised
once through the same line-ending rule the paste flow uses, and returned as text inside a
`FetchedSource`. Nothing in it is logged, executed, interpreted as markup structure or copied into a
refusal.

What an operator still owns
---------------------------
The client's default transport verifies TLS with the system trust store, and this adapter never
widens that. Name resolution here is pre-flight: a connection re-resolves the host inside the
transport, so DNS-rebinding protection remains an egress-control prerequisite (L1-01) rather than
something four lines of adapter can promise. Rate limiting, robots/terms compliance and an egress
allowlist are operator concerns of the same milestone.
"""

from __future__ import annotations

import html
import re
import socket
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Final
from urllib.parse import urljoin, urlsplit

import httpx

from roleward.engine.contracts.sources import normalise_source_text
from roleward.engine.ports.source_acquisition import (
    MAX_FETCHED_TEXT_BYTES,
    TEXT_ENCODING,
    AcquisitionRefusal,
    FetchedSource,
    SourceAcquisitionError,
    is_public_destination,
    require_public_destination,
)

#: Most redirect hops one chain may contain before the fetch is refused.
#:
#: A job advert that moves once or twice is ordinary (an old posting path, a locale redirect); a
#: chain longer than three is a cycle or a hostile bounce. The bound keeps one fetch to at most four
#: exchanges, and every hop still passes the full destination gate before it is requested.
MAX_REDIRECT_HOPS: Final[int] = 3

#: Most bytes one response body may occupy before it is refused.
#:
#: It sits above `MAX_FETCHED_TEXT_BYTES` because text extraction (tag stripping, entity unescaping,
#: whitespace collapsing) only ever shrinks a body: a page of ordinary advert markup needs headroom
#: to yield a storable document. Four times the stored ceiling still keeps one read bounded far
#: below D-24's 2 MiB per-source ceiling for live research, and the extracted text is checked
#: against `MAX_FETCHED_TEXT_BYTES` itself before anything is returned.
MAX_RESPONSE_BYTES: Final[int] = 4 * MAX_FETCHED_TEXT_BYTES

#: Wall-clock budget of one whole fetch, hops included, in seconds.
#:
#: A learner is waiting on this request and a job advert is a single small document, so ten seconds
#: is generous for the read while staying well inside D-24's thirty-second per-fetch ceiling. The
#: same budget covers every hop and every read, so a chain of slow answers cannot outlive it.
FETCH_TIMEOUT_SECONDS: Final[float] = 10.0

#: Port a locator that names none is fetched on.
DEFAULT_HTTPS_PORT: Final[int] = 443

#: Media types a job advert legitimately arrives as.
#:
#: `text/html` is a posting page and `text/plain` is a plain-text advert; those two are what the
#: fixture adapter's pages are (it models text and declares no type). Anything else — a PDF, an
#: image, a feed, a JSON blob — is refused without being parsed, because none of them is a text
#: source this adapter may turn into a citation.
ALLOWED_CONTENT_TYPES: Final[tuple[str, ...]] = ("text/html", "text/plain")

#: Statuses that move the fetch to another destination.
REDIRECT_STATUSES: Final[frozenset[int]] = frozenset({301, 302, 303, 307, 308})

#: Partial-content status, refused like a non-success one: half a document is not a source.
PARTIAL_CONTENT_STATUS: Final[int] = 206

#: The complete request header set this adapter may send.
#:
#: `Accept` asks for the two types the allowlist admits, `Accept-Encoding: identity` keeps the
#: exchange uncompressed so no compressed body is inflated, and the user agent names the project on
#: the reserved `.invalid` documentation host. There is deliberately no `Cookie`, `Authorization` or
#: `Referer` entry: a fetched page never sees a credential it did not issue, and a hop never learns
#: where the fetch came from.
REQUEST_HEADERS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "Accept": "text/html, text/plain;q=0.9",
        "Accept-Encoding": "identity",
        "User-Agent": "RolewardSources/1.0 (job-advert intake; +https://roleward.invalid)",
    }
)

#: Safe text a transport failure, a timeout or an unreadable answer carries.
UNREADABLE_SOURCE_MESSAGE: Final[str] = (
    "the locator could not be read: the connection failed, the fetch timed out, or the response "
    "was not a successful page, so no source is returned; paste the advert text instead"
)

#: Safe text a redirect chain over its hop bound carries.
REDIRECT_LIMIT_MESSAGE: Final[str] = (
    f"the redirect chain does not settle within {MAX_REDIRECT_HOPS} hops, so it is refused; paste "
    "the advert text instead"
)

#: Safe text a redirect hop the destination gate refuses carries.
REDIRECT_REFUSED_MESSAGE: Final[str] = (
    "a redirect hop is not a public https destination, so it is refused before that hop is "
    "fetched; paste the advert text instead"
)

#: Safe text a redirect status without a usable target carries.
REDIRECT_WITHOUT_TARGET_MESSAGE: Final[str] = (
    "a redirect hop named no fetchable destination, so the chain is refused; paste the advert text "
    "instead"
)

#: Safe text a host whose resolved addresses are not public carries.
RESOLVED_ADDRESS_MESSAGE: Final[str] = (
    "the locator's host resolves to an address that is not public internet space — loopback, "
    "private, link-local, shared, unspecified, multicast, documentation or a metadata address — so "
    "it is refused before a connection is made; paste the advert text instead"
)

#: Safe text an oversize response carries; it names the cap and never the content.
OVERSIZE_SOURCE_MESSAGE: Final[str] = (
    f"the response is larger than the {MAX_RESPONSE_BYTES}-byte read cap, so it is refused instead "
    "of being truncated; paste the advert text instead"
)

#: Safe text a response of a media type this adapter does not read carries.
UNSUPPORTED_CONTENT_TYPE_MESSAGE: Final[str] = (
    "the response did not declare text/html or text/plain, so it is refused without being "
    "parsed; paste the advert text instead"
)

#: Safe text a hop whose locator is not fetchable carries.
UNSUPPORTED_LOCATOR_MESSAGE: Final[str] = (
    "the locator is not a fetchable https endpoint — it names no host or an unusable port — so it "
    "is refused; paste the advert text instead"
)

#: Safe text a response with no extractable text carries.
EMPTY_SOURCE_MESSAGE: Final[str] = (
    "the response carried no extractable text, so there is no source to save; paste the advert "
    "text instead"
)

#: Elements whose contents are never text: a script, a stylesheet or a fallback block.
#:
#: The body bound keeps the expression linear on ordinary markup, and nothing here is executed or
#: resolved — the content is dropped, never read as code or as a resource reference.
_INACTIVE_ELEMENTS: Final[re.Pattern[str]] = re.compile(
    r"<(script|style|noscript|template)\b[^>]{0,2048}>.*?</\1\s*>",
    re.IGNORECASE | re.DOTALL,
)
_COMMENT: Final[re.Pattern[str]] = re.compile(r"<!--.{0,65536}?-->", re.DOTALL)

#: Block-level boundaries, each replaced by a line break so paragraphs stay separable.
_BLOCK_BOUNDARY: Final[re.Pattern[str]] = re.compile(
    r"</?(?:br|p|div|li|tr|td|th|h[1-6]|section|article|header|footer|main|ul|ol|dl|dt|dd|table"
    r"|blockquote|pre|hr)\b[^>]{0,2048}>",
    re.IGNORECASE,
)

#: Any remaining tag, including an attribute carrying a locator, a script handler or a style.
_TAG: Final[re.Pattern[str]] = re.compile(r"<[^>]{0,2048}>")

#: Two or more line breaks, collapsed to one paragraph boundary after whitespace normalisation.
_BLANK_LINE_RUN: Final[re.Pattern[str]] = re.compile(r"\n{2,}")

#: One address resolver: host and port in, textual IP addresses out.
#:
#: Production passes `socket.getaddrinfo`; the default suite passes a synthetic mapping, so no name
#: leaves the machine and no real DNS answer decides a test.
type AddressResolver = Callable[[str, int], Sequence[str]]


@dataclass(frozen=True, slots=True)
class _Deadline:
    """One fetch's wall-clock budget, shared by every hop and every read.

    Attributes:
        clock: Monotonic reading source, injected so an elapsed budget is provable without
            sleeping.
        started: Reading taken when the fetch began.
        limit_seconds: Budget the elapsed time must stay under.
    """

    clock: Callable[[], float]
    started: float
    limit_seconds: float

    def expired(self) -> bool:
        """Report whether the fetch has reached its time cap.

        Returns:
            True when the elapsed reading is at or past the limit. The comparison is inclusive, so
            a fetch landing exactly on the cap is refused rather than returned.
        """
        return self.clock() - self.started >= self.limit_seconds


@dataclass(frozen=True, slots=True)
class _Exchange:
    """One response reduced to what the adapter may act on.

    Attributes:
        status: HTTP status code the transport answered with.
        location: Raw `Location` header of a redirect, otherwise `None`.
        media_type: Lowercased media type without parameters of a success response, otherwise
            `None`.
        body: Fully read body of a success response, otherwise `None`. It is never a partial body.
    """

    status: int
    location: str | None
    media_type: str | None
    body: bytes | None


class HttpSourceAcquisition:
    """Live `SourceAcquisition` over one injected `httpx` transport and one injected resolver.

    A bare instance uses `httpx`'s default TLS-verifying network transport and
    `socket.getaddrinfo`, which is what a deployment serves. A test passes an `httpx.MockTransport`
    and a synthetic resolver, so the default suite opens no socket, resolves no name and reaches no
    host. The adapter holds no per-call state: every fetch builds its own client, follows the same
    gate order, and keeps nothing between calls.
    """

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        resolver: AddressResolver | None = None,
        clock: Callable[[], float] | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        """Bind the adapter to its transport, resolver, budget clock and instant source.

        Args:
            transport: `httpx` transport to send through. `None` uses the client's default verifying
                network transport, which is the only production value; a test injects an
                `httpx.MockTransport` so no connection is possible.
            resolver: Address resolver consulted before every hop. `None` uses
                `socket.getaddrinfo`; a test injects a synthetic mapping so no name is resolved.
            clock: Monotonic clock for the wall-clock budget. `None` uses `time.monotonic`.
            now: Current-time source for the retrieved-at date. `None` uses `datetime.now(UTC)`.

        Raises:
            ValueError: If a callable argument is not callable, which is a configuration defect
                rather than a fetch outcome.
        """
        if resolver is not None and not callable(resolver):
            raise ValueError("resolver must be callable")
        if clock is not None and not callable(clock):
            raise ValueError("clock must be callable")
        if now is not None and not callable(now):
            raise ValueError("now must be callable")
        self._transport = transport
        self._resolver: AddressResolver = resolver or _resolve_addresses
        self._clock: Callable[[], float] = clock or time.monotonic
        self._now: Callable[[], datetime] = now or _utc_now

    def fetch(self, locator: str) -> FetchedSource:
        """Read one locator into the text a snapshot will keep.

        The submitted locator passes the T23 destination gate before a client exists, each redirect
        target passes the same gate before its hop is fetched, every resolved address is checked
        before a connection is made, and the body is read against a byte cap and a shared
        wall-clock budget.

        Args:
            locator: Locator the caller submitted, for example a job-advert URL. It is untrusted
                input: it selects a source and never grants access to one, and it is never copied
                into a refusal.

        Returns:
            The extracted text, normalised once, with the final hop's canonical locator, the
            retrieval instant and the UTF-8 byte count.

        Raises:
            SourceAcquisitionError: With kind `UNSUPPORTED_LOCATOR` for a locator or hop the fetch
                policy does not accept (a non-https scheme, embedded credentials, a disallowed
                media type), `UNSAFE_DESTINATION` for a private, loopback, metadata or local-only
                destination or an unsettled redirect chain, `OVERSIZE` for a body or text past its
                cap, and `BLOCKED` for a transport failure, a timeout or an unreadable answer.
            ValueError: If the injected instant source returns a naive datetime, which is a
                configuration defect rather than a fetch outcome.
        """
        started = self._clock()
        deadline = _Deadline(
            clock=self._clock, started=started, limit_seconds=FETCH_TIMEOUT_SECONDS
        )
        # The submitted locator is a hop too, so the public-destination gate runs before any client
        # is built and before the resolver is asked about the host.
        url = require_public_destination(locator)
        hops = 0
        with self._client() as client:
            while True:
                # Resolution is pre-flight for this hop: one non-public answer refuses the fetch
                # before the transport can open a connection to it.
                self._require_resolved_public(url)
                if deadline.expired():
                    raise _unreadable()
                exchange = self._exchange(client, url, deadline)
                if exchange.status in REDIRECT_STATUSES:
                    # A cycle or a hostile chain stops here; the target of a refused hop is never
                    # requested and never resolved.
                    if hops >= MAX_REDIRECT_HOPS:
                        raise _redirect_limit()
                    hops += 1
                    url = _redirect_target(url, exchange.location)
                    continue
                # A 206 is half a document and any other non-2xx is no document at all; neither is
                # a source, and neither is quoted to the learner.
                if not 200 <= exchange.status < 300 or exchange.status == PARTIAL_CONTENT_STATUS:
                    raise _unreadable()
                if exchange.body is None:
                    raise _unreadable()
                return self._source(url, exchange)

    def _client(self) -> httpx.Client:
        """Build the one client configuration every fetch uses.

        Returns:
            A client that follows no redirect of its own (every hop is gated here), reads no proxy
            or netrc file from the environment, holds no cookie jar, offers no authentication, has
            one sequential connection, keeps the transport's TLS verification and sends exactly
            `REQUEST_HEADERS`.
        """
        return httpx.Client(
            transport=self._transport,
            follow_redirects=False,
            trust_env=False,
            cookies=None,
            headers=dict(REQUEST_HEADERS),
            timeout=httpx.Timeout(FETCH_TIMEOUT_SECONDS),
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=0),
        )

    def _require_resolved_public(self, locator: str) -> None:
        """Refuse a hop whose resolved addresses are not all public internet space.

        Args:
            locator: Canonical locator of the hop about to be fetched.

        Raises:
            SourceAcquisitionError: With kind `UNSAFE_DESTINATION` when the resolver answers with
                no address, an address that does not parse, or any address the port's
                `is_public_destination` refuses; kind `UNSUPPORTED_LOCATOR` when the hop names port
                zero, which is not a fetchable HTTPS endpoint; and kind `BLOCKED` when the resolver
                cannot answer at all.
        """
        parts = urlsplit(locator)
        host = parts.hostname
        if host is None:
            raise _unsupported_locator()
        port = parts.port
        if port == 0:
            # Port zero is not an HTTPS endpoint: resolving it as 443 would check one destination
            # while naming another.
            raise _unsupported_locator()
        try:
            addresses = tuple(self._resolver(host, DEFAULT_HTTPS_PORT if port is None else port))
        except OSError as error:
            # The name could not be resolved, so there is nothing to prove and nothing to fetch.
            raise _unreadable() from error
        if not addresses:
            # An empty answer proves nothing; it is a refusal, not a resolution.
            raise _resolved_address_refusal()
        for address in addresses:
            # Every answer must be public: one private answer is enough to refuse the hop, even
            # when another answer would have been routable.
            if not is_public_destination(address):
                raise _resolved_address_refusal()

    def _exchange(self, client: httpx.Client, url: str, deadline: _Deadline) -> _Exchange:
        """Send one request and reduce its answer to a typed exchange.

        Args:
            client: Configured client for this fetch.
            url: Canonical, already gated locator of this hop.
            deadline: Budget shared by every hop and every read of this fetch.

        Returns:
            The status and, for a redirect, its target; for a success, its media type and fully read
            body.

        Raises:
            SourceAcquisitionError: With kind `BLOCKED` when the transport fails or the budget is
                reached, `UNSUPPORTED_LOCATOR` when the declared media type is not on the allowlist,
                and `OVERSIZE` when the declared or actual body exceeds `MAX_RESPONSE_BYTES`.
        """
        try:
            with client.stream("GET", url) as response:
                status = response.status_code
                headers = response.headers
                if status in REDIRECT_STATUSES:
                    return _Exchange(
                        status=status,
                        location=headers.get("location"),
                        media_type=None,
                        body=None,
                    )
                if not 200 <= status < 300:
                    return _Exchange(
                        status=status,
                        location=None,
                        media_type=None,
                        body=None,
                    )
                media_type = _media_type(headers.get("content-type"))
                # The media type is decided from the headers, before a byte of the body is read, so
                # a page this adapter does not read is never buffered or parsed.
                if media_type not in ALLOWED_CONTENT_TYPES:
                    raise _unsupported_content_type()
                body = _read_body(response, deadline)
                return _Exchange(status=status, location=None, media_type=media_type, body=body)
        except httpx.TimeoutException as error:
            raise _unreadable() from error
        except httpx.HTTPError as error:
            # Connection, protocol and decoding failures share one closed kind: nothing about the
            # exchange produced a source, and the transport's own text is never reported.
            raise _unreadable() from error
        finally:
            # A response may still set a cookie even though none was sent; clearing the jar after
            # every exchange keeps a later hop from inheriting one.
            client.cookies.clear()

    def _source(self, locator: str, exchange: _Exchange) -> FetchedSource:
        """Turn one successful exchange into the value a caller saves.

        Args:
            locator: Canonical locator of the final hop.
            exchange: The gated success response.

        Returns:
            The extracted text with its locator, retrieval instant and UTF-8 byte count.

        Raises:
            SourceAcquisitionError: With kind `BLOCKED` when extraction yields no text and kind
                `OVERSIZE` when the extracted text exceeds `MAX_FETCHED_TEXT_BYTES`.
            ValueError: If the injected instant source returns a naive datetime.
        """
        body = exchange.body
        if body is None:
            raise _unreadable()
        # Decoding is one rule for every page: UTF-8 with replacement. A declared charset is
        # untrusted metadata, and replacement means no undecodable byte becomes an escape or a
        # dropped offset.
        decoded = body.decode(TEXT_ENCODING, errors="replace")
        extracted = (
            _plain_text(decoded) if exchange.media_type == "text/plain" else _html_text(decoded)
        )
        text = normalise_source_text(extracted)
        if not text.strip():
            raise _empty_source()
        stored_bytes = text.encode(TEXT_ENCODING)
        # The text ceiling is the ingest boundary's own number: a fetch may not return what the
        # paste flow would refuse, and content over it is refused rather than truncated.
        if len(stored_bytes) > MAX_FETCHED_TEXT_BYTES:
            raise _oversize(
                f"the extracted text is {len(stored_bytes)} bytes of UTF-8 but the ceiling is "
                f"{MAX_FETCHED_TEXT_BYTES}; oversize content is refused rather than truncated",
                limit=MAX_FETCHED_TEXT_BYTES,
            )
        fetched_at = self._now()
        if fetched_at.utcoffset() is None:
            raise ValueError("the injected current-time source must carry a timezone")
        return FetchedSource(
            locator=locator,
            text=text,
            fetched_at=fetched_at,
            byte_count=len(stored_bytes),
        )


def _read_body(response: httpx.Response, deadline: _Deadline) -> bytes:
    """Read one response body under the byte cap and the wall-clock budget.

    Args:
        response: Streaming success response whose media type already passed the allowlist.
        deadline: Budget shared by every hop and every read.

    Returns:
        The body bytes, at most `MAX_RESPONSE_BYTES`.

    Raises:
        SourceAcquisitionError: With kind `OVERSIZE` when the declared or actual size exceeds
            `MAX_RESPONSE_BYTES`, and kind `BLOCKED` when the budget is reached mid-read.
    """
    declared = _declared_length(response.headers.get("content-length"))
    # A declared oversize body is refused before a byte is read; a lying or absent length is still
    # caught by the streaming counter below.
    if declared is not None and declared > MAX_RESPONSE_BYTES:
        raise _oversize(OVERSIZE_SOURCE_MESSAGE)
    body = bytearray()
    for chunk in response.iter_bytes():
        # The budget is checked before every chunk so a slow trickle cannot outlive the fetch while
        # each individual read still looks healthy.
        if deadline.expired():
            raise _unreadable()
        # Check before extending, so one oversized chunk never allocates past the cap.
        if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
            raise _oversize(OVERSIZE_SOURCE_MESSAGE)
        body.extend(chunk)
    if deadline.expired():
        raise _unreadable()
    return bytes(body)


def _plain_text(decoded: str) -> str:
    """Return a plain-text response unchanged apart from trailing padding on each line.

    Args:
        decoded: Body decoded as UTF-8 with replacement.

    Returns:
        The text with trailing spaces and tabs removed from each line, so a rendered advert does
        not carry the padding its template added. Line endings are normalised later, once, by the
        contract's own helper; the text is otherwise exactly what was sent.
    """
    # Split on LF only, so a trailing newline survives: the document is returned as it was sent,
    # and line-ending normalisation happens once afterwards in the contract's own helper.
    return "\n".join(line.rstrip(" \t") for line in decoded.split("\n"))


def _html_text(decoded: str) -> str:
    """Extract readable text from one HTML page without a DOM, a script or a resource fetch.

    The extraction is deliberately shallow and rule-based: inactive elements (script, style,
    noscript, template) and comments are dropped, block-level boundaries become line breaks, the
    remaining tags are removed so no attribute value — a locator, a handler or a style — survives,
    entities are unescaped by the standard library, and each line is whitespace-normalised. Nothing
    is executed, nothing is resolved and no attribute is interpreted, which is what keeps this a
    text extraction rather than a browser.

    Args:
        decoded: Body decoded as UTF-8 with replacement.

    Returns:
        The page's text, one paragraph-separated block per line group, with blank runs collapsed
        to a single boundary. An empty string means the page carried no extractable text.
    """
    without_code = _INACTIVE_ELEMENTS.sub("\n", decoded)
    without_comments = _COMMENT.sub("\n", without_code)
    with_boundaries = _BLOCK_BOUNDARY.sub("\n", without_comments)
    # An inline tag is replaced by a space so two words either side of it never run together.
    tagless = html.unescape(_TAG.sub(" ", with_boundaries))
    lines = [" ".join(line.split()) for line in tagless.splitlines()]
    return _BLANK_LINE_RUN.sub("\n\n", "\n".join(lines)).strip()


def _media_type(value: str | None) -> str | None:
    """Return one declared media type without its parameters.

    Args:
        value: Raw `Content-Type` header, or `None` when the response declared none.

    Returns:
        The lowercased media type, or `None` when the header is absent or blank. A response with no
        declared type is refused by the caller rather than guessed from its bytes.
    """
    if value is None:
        return None
    media_type = value.split(";", 1)[0].strip().casefold()
    return media_type or None


def _declared_length(value: str | None) -> int | None:
    """Read one declared body length, refusing anything that is not a non-negative integer.

    Args:
        value: Raw `Content-Length` header, or `None` when the response declared none.

    Returns:
        The declared byte count, or `None` when the header is absent or unusable. An unusable value
        is treated as absent: the streaming counter still bounds the read.
    """
    if value is None:
        return None
    candidate = value.strip()
    return int(candidate) if candidate.isdigit() else None


def _redirect_target(current: str, location: str | None) -> str:
    """Resolve and gate one redirect target before its hop may be fetched.

    Args:
        current: Canonical locator that answered the redirect.
        location: Raw `Location` header, or `None` when the response carried none.

    Returns:
        The canonical target locator.

    Raises:
        SourceAcquisitionError: With kind `UNSAFE_DESTINATION` when the hop names no target, and
            with the gate's own kind — `UNSAFE_DESTINATION` for a refused destination,
            `UNSUPPORTED_LOCATOR` for a scheme, authority or credential rule — when it does. The
            kind is the port's, not a new one, and the message names the rule rather than the
            target.
    """
    if location is None or not location.strip():
        raise SourceAcquisitionError(
            AcquisitionRefusal.UNSAFE_DESTINATION,
            REDIRECT_WITHOUT_TARGET_MESSAGE,
            details={"field": "locator"},
        )
    try:
        target = urljoin(current, location)
    except ValueError as error:
        raise _unsupported_locator() from error
    try:
        return require_public_destination(target)
    except SourceAcquisitionError as error:
        # The gate's kind is kept so a caller switches on the same closed value it would for a
        # submitted locator; only the text changes, and it names no target.
        raise SourceAcquisitionError(
            error.kind, REDIRECT_REFUSED_MESSAGE, details={"field": "locator"}
        ) from error


def _resolve_addresses(host: str, port: int) -> tuple[str, ...]:
    """Resolve one host to its textual addresses before a request is made.

    Args:
        host: Lowercased host of a canonical locator, with IPv6 brackets already removed.
        port: Port the locator names, 443 when it names none.

    Returns:
        The unique addresses the system resolver returned, in resolver order.

    Raises:
        OSError: When the resolver cannot answer; the caller maps it to a closed refusal.
    """
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses: list[str] = []
    for info in infos:
        address = info[4][0]
        if isinstance(address, str) and address not in addresses:
            addresses.append(address)
    return tuple(addresses)


def _utc_now() -> datetime:
    """Return the current instant with a timezone, the default retrieval date source.

    Returns:
        A timezone-aware UTC timestamp, so a stored capture date is never naive.
    """
    return datetime.now(UTC)


def _unreadable() -> SourceAcquisitionError:
    """Build the refusal for an exchange that produced no source.

    Returns:
        The failure to raise at the call site; it names no host, no locator and no answer.
    """
    return SourceAcquisitionError(
        AcquisitionRefusal.BLOCKED, UNREADABLE_SOURCE_MESSAGE, details={"field": "locator"}
    )


def _redirect_limit() -> SourceAcquisitionError:
    """Build the refusal for a redirect chain that does not settle inside its hop bound.

    Returns:
        The failure to raise at the call site; it names the bound, never the chain.
    """
    return SourceAcquisitionError(
        AcquisitionRefusal.UNSAFE_DESTINATION,
        REDIRECT_LIMIT_MESSAGE,
        details={"field": "locator"},
    )


def _resolved_address_refusal() -> SourceAcquisitionError:
    """Build the refusal for a host whose resolved addresses are not all public.

    Returns:
        The failure to raise at the call site; it names no address and no host.
    """
    return SourceAcquisitionError(
        AcquisitionRefusal.UNSAFE_DESTINATION,
        RESOLVED_ADDRESS_MESSAGE,
        details={"field": "locator"},
    )


def _unsupported_locator() -> SourceAcquisitionError:
    """Build the refusal for a hop whose locator is not a fetchable https endpoint.

    Returns:
        The failure to raise at the call site, using the port's own unsupported-locator kind.
    """
    return SourceAcquisitionError(
        AcquisitionRefusal.UNSUPPORTED_LOCATOR,
        UNSUPPORTED_LOCATOR_MESSAGE,
        details={"field": "locator"},
    )


def _unsupported_content_type() -> SourceAcquisitionError:
    """Build the refusal for a response of a media type this adapter does not read.

    Returns:
        The failure to raise at the call site. The kind is `UNSUPPORTED_LOCATOR` rather than the
        transient one: the resource at this locator is durably not a text source, so offering a
        retry would mislead the learner who should paste the advert instead.
    """
    return SourceAcquisitionError(
        AcquisitionRefusal.UNSUPPORTED_LOCATOR,
        UNSUPPORTED_CONTENT_TYPE_MESSAGE,
        details={"field": "locator"},
    )


def _empty_source() -> SourceAcquisitionError:
    """Build the refusal for a page with no extractable text.

    Returns:
        The failure to raise at the call site; it names no page and no excerpt.
    """
    return SourceAcquisitionError(
        AcquisitionRefusal.BLOCKED, EMPTY_SOURCE_MESSAGE, details={"field": "locator"}
    )


def _oversize(message: str, *, limit: int = MAX_RESPONSE_BYTES) -> SourceAcquisitionError:
    """Build the refusal for content past a byte cap.

    Args:
        message: Safe text stating the cap that was exceeded; it never quotes the content.
        limit: Cap the refusal reports, one of the two the adapter enforces.

    Returns:
        The failure to raise at the call site, with D-06's allowlisted `text` field and the cap.
    """
    return SourceAcquisitionError(
        AcquisitionRefusal.OVERSIZE,
        message,
        details={"field": "text", "limit": limit},
    )
