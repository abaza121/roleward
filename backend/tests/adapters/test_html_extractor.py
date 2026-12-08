"""Adapter tests for the safe HTML extractor: gate order, caps, selectors, spans and metadata-only.

SEARCH.02 requires one bounded, citation-only extractor over `httpx` and BeautifulSoup. These tests
prove the properties the card fixes, without a network call:

* a non-HTTPS scheme, a non-allowlisted host, a private/loopback/link-local/metadata address and a
  redirect to one are refused before the request they would make, with a typed `ExtractionRefusal`;
* a response over 2 MiB and a fetch that reaches 30 seconds are refused at the cap, never truncated;
* each per-host selector extracts main content and excludes navigation, the generic fallback marks
  its result heuristic, and a missing selector never falls through to a guess;
* a metadata-only source returns title, publisher, locator, licence, attribution and a reason with
  no text, no span and no excerpt;
* every span is exact (`text[start:end] == excerpt`), and re-extracting the same bytes yields the
  same spans and content hash;
* malformed markup, a missing selector match and an unexpected media type degrade to metadata-only
  or a typed refusal, never to a fabricated passage.

Everything is synthetic and offline. `httpx.MockTransport` answers every request, a synthetic
resolver returns public documentation addresses, and the clock and current time are injected. The
suite's autouse network guard stays active: no DNS lookup, socket, search provider or live page is
reached. `tests/live/test_free_search.py` is deliberately not created or run; live search evidence
belongs to SEARCH.03 and needs the owner's request budget.
"""

from __future__ import annotations

import ast
import hashlib
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import httpx
import pytest

from roleward.adapters.extract.html import (
    DEFAULT_HOST_RIGHTS,
    EXTRACTION_PAGE_HOSTS,
    HEURISTIC_FALLBACK_PROFILES,
    MAX_DOM_DEPTH,
    PROFILE_SELECTORS,
    REQUEST_HEADERS,
    USER_AGENT,
    AddressResolver,
    HostRights,
    SafeHtmlExtractor,
    SelectorProfile,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.sources import SourceAccessState, SourceReusePolicy
from roleward.engine.ports.extract import (
    ALLOWED_CONTENT_TYPES,
    BASE_ALLOWED_HOSTS,
    MAX_FETCH_SECONDS,
    MAX_REDIRECTS,
    MAX_SOURCE_BYTES,
    MAX_SPANS_PER_SOURCE,
    MAX_TRANSIENT_RETRIES,
    OPTIONAL_ALLOWED_HOSTS,
    REFUSAL_CODES,
    ExtractedSource,
    ExtractionError,
    ExtractionMode,
    ExtractionReason,
    ExtractionRefusal,
    ExtractionRequest,
    raw_content_hash,
)
from roleward.engine.ports.topic_research import PassageReuse

#: Backend root resolved from this file, so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: Adapter module the import and call scans read.
ADAPTER_MODULE_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "adapters" / "extract" / "html.py"

#: Port module the import and call scans read.
PORT_MODULE_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "engine" / "ports" / "extract.py"

#: One synthetic snapshot identifier; the extractor never mints one itself.
SNAPSHOT_ID: Final[str] = "source:0190f3e0-0000-7000-8000-000000000001"

#: Applicability of every synthetic source.
APPLICABILITY: Final[str] = "version-independent"

#: Fixed retrieval instant, so a snapshot is reproducible without reading a clock.
FIXED_NOW: Final[datetime] = datetime(2026, 4, 5, 6, 7, 8, tzinfo=UTC)

#: A public unicast address the synthetic resolver returns for every approved host.
PUBLIC_ADDRESS: Final[str] = "93.184.216.34"

#: The default locator a test extracts when it does not care which approved path it uses.
LEARN_URL: Final[str] = "https://learn.microsoft.com/en-us/dotnet/example"

#: A synthetic Stack Overflow question locator: the page host a Stack Exchange API result links to.
STACK_OVERFLOW_URL: Final[str] = "https://stackoverflow.com/questions/1000001/synthetic-async"

#: The same synthetic question on the `www` form of the page host.
STACK_OVERFLOW_WWW_URL: Final[str] = (
    "https://www.stackoverflow.com/questions/1000001/synthetic-async"
)

#: Addresses the resolved-address gate must refuse.
UNSAFE_ADDRESSES: Final[tuple[str, ...]] = (
    "127.0.0.1",  # Loopback.
    "10.0.0.1",  # Private.
    "192.168.1.1",  # Private.
    "169.254.169.254",  # Cloud metadata, link-local.
    "169.254.170.2",  # ECS task metadata, link-local.
    "100.100.100.200",  # Alibaba Cloud metadata, shared address space.
    "::1",  # IPv6 loopback.
    "fe80::1",  # IPv6 link-local.
    "fd00:ec2::254",  # AWS IPv6 metadata, unique-local.
    "224.0.0.1",  # Multicast.
    "0.0.0.0",  # Unspecified.
    "64:ff9b::7f00:1",  # NAT64-translated IPv4 loopback.
    "64:ff9b::a9fe:a9fe",  # NAT64-translated IPv4 metadata.
)

#: Locators outside the extraction allowlist and the typed refusal each must keep producing. The
#: mapping is pinned so a later widening shows up as a member that stops refusing instead of
#: passing silently: sibling Stack Exchange sites, `www` look-alikes, a numeric-only host and a
#: zero port are all still refused, and the two admitted page hosts are the only members the
#: allowlist gained.
REFUSED_LOCATORS: Final[Mapping[str, ExtractionRefusal]] = {
    "https://example.com/example": ExtractionRefusal.HOST_NOT_ALLOWED,
    "https://learn.microsoft.com.evil.test/example": ExtractionRefusal.HOST_NOT_ALLOWED,
    "https://sub.learn.microsoft.com/example": ExtractionRefusal.HOST_NOT_ALLOWED,
    "https://stackexchange.com/questions/1": ExtractionRefusal.HOST_NOT_ALLOWED,
    "https://meta.stackoverflow.com/questions/1": ExtractionRefusal.HOST_NOT_ALLOWED,
    "https://synthetic.stackoverflow.com/questions/1": ExtractionRefusal.HOST_NOT_ALLOWED,
    "https://stackoverflow.com.example.test/questions/1": ExtractionRefusal.HOST_NOT_ALLOWED,
    "https://www.stackoverflow.com.example.test/questions/1": ExtractionRefusal.HOST_NOT_ALLOWED,
    "https://api.search.brave.com/res/v1/web/search?q=synthetic": (
        ExtractionRefusal.HOST_NOT_ALLOWED
    ),
    "https://stackoverflow.com:0/questions/1": ExtractionRefusal.INVALID_LOCATOR,
    "http://stackoverflow.com/questions/1": ExtractionRefusal.UNSUPPORTED_SCHEME,
}

#: Calls an adapter that executes untrusted markup or a shell might use.
FORBIDDEN_CALLS: Final[frozenset[str]] = frozenset(
    {"eval", "exec", "compile", "__import__", "system", "popen", "check_output"}
)

#: Modules the adapter may not import: a browser or process runner would add ambient authority.
ADAPTER_FORBIDDEN_IMPORTS: Final[frozenset[str]] = frozenset(
    {
        "aiohttp",
        "asyncio",
        "os",
        "playwright",
        "pyppeteer",
        "requests",
        "selenium",
        "subprocess",
        "tempfile",
    }
)

#: Modules the transport-free port may not import.
PORT_FORBIDDEN_IMPORTS: Final[frozenset[str]] = frozenset(
    {
        "aiohttp",
        "asyncio",
        "bs4",
        "httpx",
        "os",
        "pathlib",
        "requests",
        "socket",
        "subprocess",
        "tempfile",
    }
)


class AddressBook:
    """Synthetic address resolver with a visible call log.

    Production resolves through `socket.getaddrinfo`; a test uses this map so no name leaves the
    machine and an address refusal can be proved before a request exists.
    """

    def __init__(
        self,
        mapping: Mapping[str, Sequence[str]] | None = None,
        *,
        default: Sequence[str] = (PUBLIC_ADDRESS,),
    ) -> None:
        """Record the addresses each host resolves to.

        Args:
            mapping: Host-to-addresses overrides. A host not named here resolves to `default`.
            default: Addresses a host without an override returns.
        """
        self._mapping = {host: tuple(addresses) for host, addresses in (mapping or {}).items()}
        self._default = tuple(default)
        self.calls: list[tuple[str, int]] = []

    def __call__(self, host: str, port: int) -> tuple[str, ...]:
        """Resolve one host and record the call.

        Args:
            host: Lowercased host of the canonical locator.
            port: Port the locator names.

        Returns:
            The configured addresses, or the default for an unnamed host.
        """
        self.calls.append((host, port))
        return self._mapping.get(host, self._default)


class FakeClock:
    """Monotonic clock whose reading a test advances explicitly."""

    def __init__(self, value: float = 0.0) -> None:
        """Start the clock at one reading.

        Args:
            value: Initial monotonic reading in seconds.
        """
        self.value = value

    def __call__(self) -> float:
        """Return the current synthetic reading.

        Returns:
            The reading most recently assigned to `value`.
        """
        return self.value


class StepClock:
    """Clock that returns a fixed sequence of readings, then repeats the last one."""

    def __init__(self, values: Sequence[float]) -> None:
        """Record the readings the next calls return.

        Args:
            values: Non-empty sequence of monotonic readings.

        Raises:
            ValueError: If the sequence is empty, because a clock must answer at least once.
        """
        if not values:
            raise ValueError("a step clock needs at least one reading")
        self._values = list(values)
        self._last = values[-1]

    def __call__(self) -> float:
        """Return the next reading in the sequence.

        Returns:
            The next recorded reading, or the last one once the sequence is exhausted.
        """
        return self._values.pop(0) if self._values else self._last


def failing_resolver(host: str, port: int) -> tuple[str, ...]:
    """Raise the resolver failure a typed transport refusal must survive.

    Args:
        host: Host that could not resolve.
        port: Port the locator named.

    Returns:
        Never returns.

    Raises:
        OSError: Always, as a synthetic resolver outage.
    """
    raise OSError(f"synthetic resolver outage for {host}:{port}")


def learn_page(
    title: str = "Synthetic guide",
    *paragraphs: str,
    extra_head: str = "",
    nav: str = "Site navigation",
) -> str:
    """Build one synthetic Microsoft Learn-shaped page.

    Args:
        title: Page title and main heading.
        paragraphs: Body paragraphs; two synthetic ones when none are supplied.
        extra_head: Additional markup inserted into `<head>`, for robots or title tests.
        nav: Navigation text that extraction must exclude.

    Returns:
        A complete HTML document with a navigation element outside `<main>`.
    """
    body_paragraphs = paragraphs or (
        "First synthetic paragraph.",
        "Second synthetic paragraph.",
    )
    body = "".join(f"<p>{paragraph}</p>" for paragraph in body_paragraphs)
    return (
        "<!doctype html><html><head>"
        f"<title>{title}</title>{extra_head}"
        "</head><body>"
        f"<nav>{nav}</nav>"
        f"<main><h1>{title}</h1>{body}</main>"
        "</body></html>"
    )


def response(
    content: bytes | str = "",
    *,
    status: int = 200,
    content_type: str | None = "text/html; charset=utf-8",
    headers: Mapping[str, str] | None = None,
) -> httpx.Response:
    """Build one synthetic response.

    Args:
        content: Body text or bytes. Text is encoded as UTF-8.
        status: HTTP status code.
        content_type: Media type header, or `None` to leave the header absent.
        headers: Additional headers to merge into the response.

    Returns:
        The response the mocked transport returns.
    """
    merged = dict(headers or {})
    if content_type is not None:
        merged.setdefault("content-type", content_type)
    body = content.encode("utf-8") if isinstance(content, str) else content
    return httpx.Response(status, content=body, headers=merged)


def stack_overflow_page(
    title: str = "Synthetic async question",
    *paragraphs: str,
    extra_head: str = "",
) -> str:
    """Build one synthetic Stack Overflow-shaped question page.

    Args:
        title: Page title and question heading.
        paragraphs: Post-body paragraphs; two synthetic ones when none are supplied.
        extra_head: Additional markup inserted into `<head>`, for robots tests.

    Returns:
        A complete HTML document whose post body is a single `.js-post-body` element, with a site
        header, navigation, a question sidebar and a footer outside it. The content is synthetic;
        no text is copied from a real question.
    """
    post_paragraphs = paragraphs or (
        "First synthetic post paragraph.",
        "Second synthetic post paragraph.",
    )
    body = "".join(f"<p>{paragraph}</p>" for paragraph in post_paragraphs)
    return (
        "<!doctype html><html><head>"
        f"<title>{title} - Stack Overflow</title>{extra_head}"
        "</head><body>"
        '<header class="s-topbar">Synthetic site header</header>'
        '<nav class="s-navigation">Site navigation</nav>'
        '<div id="mainbar">'
        f"<h1>{title}</h1>"
        '<div class="js-post-body">'
        f"{body}<pre><code>await fetchSynthetic();</code></pre>"
        "</div>"
        "</div>"
        '<aside class="sidebar">Related questions sidebar</aside>'
        "<footer>Site footer</footer>"
        "</body></html>"
    )


def stack_overflow_page_without_post_body(title: str = "Synthetic heuristic question") -> str:
    """Build one synthetic Stack Overflow page with no documented post-body class.

    Args:
        title: Page title and question heading.

    Returns:
        A document without `.js-post-body`, `.s-prose` or `article`, but with a `main` region, so
        only the generic heuristic list can select a container. The content is synthetic.
    """
    return (
        "<!doctype html><html><head>"
        f"<title>{title} - Stack Overflow</title>"
        "</head><body>"
        '<nav class="s-navigation">Site navigation</nav>'
        f"<main><h1>{title}</h1>"
        '<div class="post-layout"><p>Heuristic synthetic paragraph.</p></div>'
        "</main>"
        '<aside class="sidebar">Related questions sidebar</aside>'
        "</body></html>"
    )


def extractor_for(
    responder: Callable[[httpx.Request], httpx.Response],
    *,
    resolver: AddressResolver | None = None,
    clock: Callable[[], float] | None = None,
    rights: Mapping[str, HostRights] | None = None,
    allow_brave: bool = False,
    timeout_seconds: float = MAX_FETCH_SECONDS,
    max_source_bytes: int = MAX_SOURCE_BYTES,
    max_redirects: int = MAX_REDIRECTS,
    max_retries: int = MAX_TRANSIENT_RETRIES,
) -> tuple[SafeHtmlExtractor, list[httpx.Request]]:
    """Build an extractor over a mocked transport and record every request it makes.

    Args:
        responder: Function that answers one request.
        resolver: Synthetic address resolver; a public-address book when omitted.
        clock: Synthetic monotonic clock; a zeroed `FakeClock` when omitted.
        rights: Optional rights overrides for already-approved hosts.
        allow_brave: Whether the optional Brave host is admitted.
        timeout_seconds: Narrowed fetch budget.
        max_source_bytes: Narrowed source byte ceiling.
        max_redirects: Narrowed redirect hop ceiling.
        max_retries: Narrowed transient retry ceiling.

    Returns:
        The extractor and the list it appends every request to, so a refusal can prove no request
        was made.
    """
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Record one request and delegate to the test's responder."""
        requests.append(request)
        return responder(request)

    extractor = SafeHtmlExtractor(
        transport=httpx.MockTransport(handler),
        resolver=resolver if resolver is not None else AddressBook(),
        clock=clock if clock is not None else FakeClock(),
        now=lambda: FIXED_NOW,
        timeout_seconds=timeout_seconds,
        max_source_bytes=max_source_bytes,
        max_redirects=max_redirects,
        max_retries=max_retries,
        allow_brave=allow_brave,
        rights=rights,
    )
    return extractor, requests


def extraction_request(locator: str = LEARN_URL) -> ExtractionRequest:
    """Build one synthetic extraction request.

    Args:
        locator: Public locator to extract.

    Returns:
        The request naming the shared synthetic snapshot identity and applicability.
    """
    return ExtractionRequest(
        locator=locator,
        snapshot_id=SNAPSHOT_ID,
        applicability=APPLICABILITY,
    )


def assert_exact_spans(result: ExtractedSource) -> None:
    """Prove every pinned span is an exact, ordered, non-overlapping slice of the text.

    Args:
        result: Readable extraction to inspect.
    """
    text = result.text
    assert text is not None
    assert result.spans
    previous_end = 0
    for span in result.spans:
        assert span.snapshot_id == SNAPSHOT_ID
        assert span.start >= previous_end
        assert text[span.start : span.end] == span.excerpt
        previous_end = span.end
    assert result.content_hash == hashlib.sha256(text.encode("utf-8")).hexdigest()


def assert_metadata_only(result: ExtractedSource, reason: ExtractionReason) -> None:
    """Prove a metadata-only result keeps provenance and carries no excerpt at all.

    Args:
        result: Metadata-only extraction to inspect.
        reason: Expected closed reason no excerpt exists.
    """
    assert result.mode is ExtractionMode.METADATA_ONLY
    assert result.is_metadata_only is True
    assert result.reason is reason
    assert result.reason is not None and result.reason.explanation
    assert result.text is None
    assert result.spans == ()
    assert result.excerpts == ()
    assert result.snapshot.reuse_policy is SourceReusePolicy.METADATA_ONLY
    assert result.reuse is PassageReuse.METADATA_ONLY
    assert result.title
    assert result.publisher
    assert result.locator.startswith("https://")
    assert result.licence
    assert result.attribution


def refusal_kind(locator: str) -> ExtractionRefusal:
    """Return the typed refusal one locator produces, proving no resolution or request happened.

    Args:
        locator: Locator the pinned allowlist must refuse.

    Returns:
        The closed refusal kind the extractor raised for that locator.

    Raises:
        AssertionError: If the locator is admitted or resolved, which would mean the allowlist
            widened past what `REFUSED_LOCATORS` pins.
    """
    resolver = AddressBook()
    extractor, requests = extractor_for(lambda request: response(learn_page()), resolver=resolver)
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request(locator))
    assert resolver.calls == []
    assert requests == []
    return caught.value.kind


def imported_roots(path: Path) -> frozenset[str]:
    """Collect the top-level module names one source file imports.

    Args:
        path: Python source file to parse.

    Returns:
        The first dotted component of every absolute import, so `os.path` contributes `os`.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            roots.add(node.module.split(".", 1)[0])
    return frozenset(roots)


def called_names(path: Path) -> frozenset[str]:
    """Collect plain function names called in one source file.

    Args:
        path: Python source file to parse.

    Returns:
        Every called `Name`, for example `eval` or `system`; attribute calls are outside this check
        because the adapter's legitimate methods share those names.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return frozenset(
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    )


# --------------------------------------------------------------------------------------------------
# Policy constants and constructor bounds
# --------------------------------------------------------------------------------------------------


def test_the_extractor_pins_the_d24_budget_and_the_exact_allowlist() -> None:
    """Pin the D-24 caps and the exact host allowlist so a later edit cannot widen them silently."""
    assert MAX_SOURCE_BYTES == 2 * 1024 * 1024
    assert MAX_FETCH_SECONDS == 30.0
    assert MAX_REDIRECTS == 5
    assert MAX_TRANSIENT_RETRIES == 1
    assert MAX_SPANS_PER_SOURCE > 0
    assert ALLOWED_CONTENT_TYPES == frozenset({"text/html", "application/xhtml+xml"})
    assert BASE_ALLOWED_HOSTS == frozenset(
        {
            "learn.microsoft.com",
            "developer.mozilla.org",
            "en.wikipedia.org",
            "api.stackexchange.com",
        }
    )
    assert OPTIONAL_ALLOWED_HOSTS == frozenset({"api.search.brave.com"})
    assert EXTRACTION_PAGE_HOSTS == frozenset({"stackoverflow.com", "www.stackoverflow.com"})
    assert HEURISTIC_FALLBACK_PROFILES == frozenset({SelectorProfile.STACK_OVERFLOW})


def test_default_rights_cover_every_approved_host_and_stay_citation_only() -> None:
    """Prove every approved host has a reviewed publisher, licence and citation-only reuse."""
    approved = BASE_ALLOWED_HOSTS | OPTIONAL_ALLOWED_HOSTS | EXTRACTION_PAGE_HOSTS
    assert set(DEFAULT_HOST_RIGHTS) >= approved
    for host in approved:
        rights = DEFAULT_HOST_RIGHTS[host]
        assert rights.publisher
        assert rights.licence
        assert rights.reuse is PassageReuse.CITATION_ONLY
    assert SafeHtmlExtractor().allowed_hosts == BASE_ALLOWED_HOSTS | EXTRACTION_PAGE_HOSTS
    assert (
        SafeHtmlExtractor(allow_brave=True).allowed_hosts
        == BASE_ALLOWED_HOSTS | EXTRACTION_PAGE_HOSTS | OPTIONAL_ALLOWED_HOSTS
    )


def test_every_selector_profile_has_a_fixed_selector_list() -> None:
    """Prove each host profile and the fallback have a non-empty, fixed selector list."""
    for profile in SelectorProfile:
        selectors = PROFILE_SELECTORS[profile]
        assert selectors
        assert all(isinstance(selector, str) and selector for selector in selectors)


@pytest.mark.parametrize(
    "build",
    [
        lambda: SafeHtmlExtractor(timeout_seconds=MAX_FETCH_SECONDS + 1),
        lambda: SafeHtmlExtractor(timeout_seconds=0),
        lambda: SafeHtmlExtractor(timeout_seconds=True),
        lambda: SafeHtmlExtractor(max_source_bytes=MAX_SOURCE_BYTES + 1),
        lambda: SafeHtmlExtractor(max_source_bytes=0),
        lambda: SafeHtmlExtractor(max_redirects=MAX_REDIRECTS + 1),
        lambda: SafeHtmlExtractor(max_redirects=-1),
        lambda: SafeHtmlExtractor(max_retries=MAX_TRANSIENT_RETRIES + 1),
    ],
)
def test_constructor_narrows_but_never_widens_the_caps(
    build: Callable[[], object],
) -> None:
    """Refuse a configuration that would widen a D-24 cap or use a non-finite bound.

    Args:
        build: Constructor call that must fail.
    """
    with pytest.raises(ValueError):
        build()


def test_constructor_refuses_a_rights_override_for_an_unapproved_host() -> None:
    """Prove the rights table cannot add a host that the allowlist refused."""
    rights = DEFAULT_HOST_RIGHTS["learn.microsoft.com"]
    with pytest.raises(ValueError):
        SafeHtmlExtractor(rights={"example.com": rights})


def test_request_contract_refuses_programmer_errors() -> None:
    """Prove the request type rejects identity, version and applicability defects."""
    with pytest.raises(ValueError):
        ExtractionRequest(locator=" ", snapshot_id=SNAPSHOT_ID, applicability=APPLICABILITY)
    with pytest.raises(ValueError):
        ExtractionRequest(
            locator=LEARN_URL,
            snapshot_id="span:0190f3e0-0000-7000-8000-000000000001",
            applicability=APPLICABILITY,
        )
    with pytest.raises(ValueError):
        ExtractionRequest(
            locator=LEARN_URL,
            snapshot_id="source:not-a-uuid7",
            applicability=APPLICABILITY,
        )
    with pytest.raises(ValueError):
        ExtractionRequest(locator=LEARN_URL, snapshot_id=SNAPSHOT_ID, applicability=" ")
    with pytest.raises(ValueError):
        ExtractionRequest(
            locator=LEARN_URL,
            snapshot_id=SNAPSHOT_ID,
            applicability=APPLICABILITY,
            version=0,
        )
    with pytest.raises(ValueError):
        ExtractionRequest(
            locator=LEARN_URL,
            snapshot_id=SNAPSHOT_ID,
            applicability=APPLICABILITY,
            version=True,
        )


def test_refusal_codes_are_typed_and_retry_is_never_promised() -> None:
    """Prove every closed refusal maps to one D-06 code and carries no retry promise."""
    for kind in ExtractionRefusal:
        error = ExtractionError(kind, "Synthetic safe refusal text.")
        assert error.code is REFUSAL_CODES[kind]
        assert error.retryable is False
        assert set(error.details) <= {"field", "limit"}


# --------------------------------------------------------------------------------------------------
# Scheme, host and address gates
# --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "locator",
    [
        "http://learn.microsoft.com/en-us/dotnet/example",
        "ftp://learn.microsoft.com/example",
        "file:///C:/synthetic/example.html",
        "data:text/html,<p>synthetic</p>",
        "javascript:void(0)",
        "//learn.microsoft.com/example",
        "learn.microsoft.com/example",
    ],
)
def test_a_non_https_scheme_is_refused_before_a_request(locator: str) -> None:
    """Refuse every non-HTTPS or schemeless locator before a transport is asked.

    Args:
        locator: Locator to refuse.
    """
    extractor, requests = extractor_for(lambda request: response(learn_page()))
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request(locator))
    assert caught.value.kind is ExtractionRefusal.UNSUPPORTED_SCHEME
    assert caught.value.code is ErrorCode.POLICY_REJECTED
    assert caught.value.details["field"] == "locator"
    assert requests == []


@pytest.mark.parametrize(
    "locator",
    [
        "https://example.com/example",
        "https://stackexchange.com/questions/1",
        "https://sub.stackoverflow.com/questions/1",
        "https://sub.learn.microsoft.com/example",
        "https://learn.microsoft.com.evil.test/example",
        "https://api.search.brave.com/res/v1/web/search?q=synthetic",
    ],
)
def test_a_non_allowlisted_host_is_refused_before_resolution_or_request(locator: str) -> None:
    """Refuse a host outside the exact allowlist without resolving it or requesting it.

    Args:
        locator: Locator naming a refused host.
    """
    resolver = AddressBook()
    extractor, requests = extractor_for(lambda request: response(learn_page()), resolver=resolver)
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request(locator))
    assert caught.value.kind is ExtractionRefusal.HOST_NOT_ALLOWED
    assert caught.value.code is ErrorCode.POLICY_REJECTED
    assert caught.value.details["field"] == "locator"
    assert resolver.calls == []
    assert requests == []


def test_the_page_hosts_are_the_only_new_allowlist_members() -> None:
    """Prove the allowlist gained exactly the two page hosts and that no refused locator changed.

    The refused set is pinned in `REFUSED_LOCATORS`, so a widening that admits one of its members
    fails this test instead of passing silently. The allowlist difference from the port's base set
    is exactly `EXTRACTION_PAGE_HOSTS`; the optional host still depends on `allow_brave` alone.
    """
    assert EXTRACTION_PAGE_HOSTS == frozenset({"stackoverflow.com", "www.stackoverflow.com"})
    assert SafeHtmlExtractor().allowed_hosts == BASE_ALLOWED_HOSTS | EXTRACTION_PAGE_HOSTS
    assert SafeHtmlExtractor().allowed_hosts.difference(BASE_ALLOWED_HOSTS) == (
        EXTRACTION_PAGE_HOSTS
    )
    assert SafeHtmlExtractor(allow_brave=True).allowed_hosts == (
        BASE_ALLOWED_HOSTS | EXTRACTION_PAGE_HOSTS | OPTIONAL_ALLOWED_HOSTS
    )
    observed = {locator: refusal_kind(locator) for locator in REFUSED_LOCATORS}
    assert observed == REFUSED_LOCATORS


def test_a_zero_port_locator_is_refused_before_resolution() -> None:
    """Refuse port zero so the resolved destination and the requested one cannot disagree."""
    resolver = AddressBook()
    extractor, requests = extractor_for(lambda request: response(learn_page()), resolver=resolver)
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request("https://learn.microsoft.com:0/example"))
    assert caught.value.kind is ExtractionRefusal.INVALID_LOCATOR
    assert resolver.calls == []
    assert requests == []


def test_the_optional_brave_host_is_refused_until_enabled() -> None:
    """Prove the optional host is admitted only by the explicit configuration flag."""
    resolver = AddressBook()
    extractor, requests = extractor_for(lambda request: response(learn_page()), resolver=resolver)
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(
            extraction_request("https://api.search.brave.com/res/v1/web/search?q=synthetic")
        )
    assert caught.value.kind is ExtractionRefusal.HOST_NOT_ALLOWED
    assert resolver.calls == []
    assert requests == []


@pytest.mark.parametrize("address", UNSAFE_ADDRESSES)
def test_a_private_loopback_link_local_metadata_or_multicast_address_is_refused(
    address: str,
) -> None:
    """Refuse every non-public address a host resolves to, before the request exists.

    Args:
        address: Resolved address the gate must refuse.
    """
    resolver = AddressBook(default=(address,))
    extractor, requests = extractor_for(lambda request: response(learn_page()), resolver=resolver)
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request())
    assert caught.value.kind is ExtractionRefusal.UNSAFE_ADDRESS
    assert caught.value.code is ErrorCode.POLICY_REJECTED
    assert caught.value.details["field"] == "locator"
    assert resolver.calls == [("learn.microsoft.com", 443)]
    assert requests == []


@pytest.mark.parametrize("address", UNSAFE_ADDRESSES)
@pytest.mark.parametrize("locator", [STACK_OVERFLOW_URL, STACK_OVERFLOW_WWW_URL])
def test_the_page_host_refuses_the_same_unsafe_resolved_addresses(
    address: str,
    locator: str,
) -> None:
    """Prove admitting the page host did not relax the resolved-address rule.

    Args:
        address: Resolved address the gate must refuse.
        locator: Admitted page-host locator that resolves to the refused address.
    """
    host = locator.removeprefix("https://").split("/", 1)[0]
    resolver = AddressBook(mapping={host: (address,)})
    extractor, requests = extractor_for(
        lambda request: response(stack_overflow_page()), resolver=resolver
    )
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request(locator))
    assert caught.value.kind is ExtractionRefusal.UNSAFE_ADDRESS
    assert caught.value.code is ErrorCode.POLICY_REJECTED
    assert caught.value.details["field"] == "locator"
    assert resolver.calls == [(host, 443)]
    assert requests == []


@pytest.mark.parametrize(
    "addresses",
    [
        (),
        ("not-an-address",),
        (PUBLIC_ADDRESS, "127.0.0.1"),
    ],
)
def test_an_empty_invalid_or_mixed_address_answer_is_refused(
    addresses: Sequence[str],
) -> None:
    """Refuse a destination unless every answer proves a public address.

    Args:
        addresses: Address list the synthetic resolver returns.
    """
    extractor, requests = extractor_for(
        lambda request: response(learn_page()),
        resolver=AddressBook(default=addresses),
    )
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request())
    assert caught.value.kind is ExtractionRefusal.UNSAFE_ADDRESS
    assert requests == []


def test_a_resolver_failure_is_a_typed_transport_refusal() -> None:
    """Map a resolver outage to a typed refusal without attempting a request."""
    extractor, requests = extractor_for(
        lambda request: response(learn_page()), resolver=failing_resolver
    )
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request())
    assert caught.value.kind is ExtractionRefusal.TRANSPORT_FAILURE
    assert requests == []


def test_a_nat64_translated_public_address_is_allowed() -> None:
    """Prove the NAT64 rule refuses translated private IPs without refusing a public one."""
    extractor, requests = extractor_for(
        lambda request: response(learn_page()),
        resolver=AddressBook(default=("64:ff9b::5db8:d822",)),
    )
    result = extractor.extract(extraction_request())
    assert result.mode is ExtractionMode.FULL
    assert len(requests) == 1


# --------------------------------------------------------------------------------------------------
# Redirects
# --------------------------------------------------------------------------------------------------


def test_a_relative_redirect_is_followed_and_revalidated() -> None:
    """Follow a relative redirect, drop its fragment and re-check its address before the hop."""
    resolver = AddressBook()

    def responder(request: httpx.Request) -> httpx.Response:
        """Answer the first hop with a redirect and the second with a clean page."""
        if request.url.path == "/start":
            return response(status=302, headers={"location": "/final#synthetic"})
        return response(learn_page())

    extractor, requests = extractor_for(responder, resolver=resolver)
    result = extractor.extract(extraction_request("https://learn.microsoft.com/start"))
    assert result.mode is ExtractionMode.FULL
    assert result.locator == "https://learn.microsoft.com/final"
    assert [str(request.url) for request in requests] == [
        "https://learn.microsoft.com/start",
        "https://learn.microsoft.com/final",
    ]
    assert resolver.calls == [("learn.microsoft.com", 443), ("learn.microsoft.com", 443)]


@pytest.mark.parametrize(
    ("location", "expected"),
    [
        ("http://learn.microsoft.com/plain", ExtractionRefusal.UNSUPPORTED_SCHEME),
        ("https://example.com/elsewhere", ExtractionRefusal.HOST_NOT_ALLOWED),
        ("https://sub.learn.microsoft.com/elsewhere", ExtractionRefusal.HOST_NOT_ALLOWED),
    ],
)
def test_a_redirect_to_an_unapproved_scheme_or_host_is_refused(
    location: str,
    expected: ExtractionRefusal,
) -> None:
    """Refuse a redirect that leaves HTTPS or the exact host allowlist.

    Args:
        location: Redirect target the first hop returns.
        expected: Typed refusal the target must produce.
    """
    extractor, requests = extractor_for(
        lambda request: response(status=302, headers={"location": location})
    )
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request())
    assert caught.value.kind is expected
    assert caught.value.details["field"] == "redirect"
    assert len(requests) == 1
    assert str(requests[0].url) == LEARN_URL


def test_a_redirect_to_a_private_address_is_refused_before_the_second_request() -> None:
    """Refuse a redirect whose next host resolves to a cloud metadata address."""
    resolver = AddressBook(mapping={"api.stackexchange.com": ("169.254.169.254",)})

    def responder(request: httpx.Request) -> httpx.Response:
        """Redirect the first hop to the host that resolves unsafely."""
        return response(
            status=302,
            headers={"location": "https://api.stackexchange.com/questions/1"},
        )

    extractor, requests = extractor_for(responder, resolver=resolver)
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request())
    assert caught.value.kind is ExtractionRefusal.UNSAFE_ADDRESS
    assert caught.value.details["field"] == "redirect"
    assert len(requests) == 1
    assert resolver.calls == [
        ("learn.microsoft.com", 443),
        ("api.stackexchange.com", 443),
    ]


def test_a_redirect_without_a_location_is_refused() -> None:
    """Refuse a redirect response that names no target."""
    extractor, requests = extractor_for(lambda request: response(status=302))
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request())
    assert caught.value.kind is ExtractionRefusal.INVALID_LOCATOR
    assert caught.value.details["field"] == "redirect"
    assert len(requests) == 1


def test_a_redirect_chain_over_the_hop_cap_is_refused() -> None:
    """Refuse a chain longer than `MAX_REDIRECTS` instead of following it further."""

    def responder(request: httpx.Request) -> httpx.Response:
        """Send every request to the next synthetic hop."""
        path = request.url.path
        remainder = path.rsplit("/", 1)[-1]
        hop = int(remainder) if remainder.isdigit() else 0
        return response(status=302, headers={"location": f"/hop/{hop + 1}"})

    extractor, requests = extractor_for(responder)
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request("https://learn.microsoft.com/hop/0"))
    assert caught.value.kind is ExtractionRefusal.REDIRECT_LIMIT
    assert caught.value.details["field"] == "redirect"
    assert caught.value.details["limit"] == MAX_REDIRECTS
    assert len(requests) == MAX_REDIRECTS + 1


def test_a_redirect_into_the_page_host_is_followed_after_revalidation() -> None:
    """Prove a redirect from an approved host to the page host is revalidated and then extracted."""
    resolver = AddressBook()

    def responder(request: httpx.Request) -> httpx.Response:
        """Redirect the first hop to the Stack Overflow question and answer it next."""
        if request.url.path == "/start":
            return response(status=302, headers={"location": STACK_OVERFLOW_URL})
        return response(stack_overflow_page())

    extractor, requests = extractor_for(responder, resolver=resolver)
    result = extractor.extract(extraction_request("https://learn.microsoft.com/start"))
    assert result.mode is ExtractionMode.FULL
    assert result.locator == STACK_OVERFLOW_URL
    assert [str(request.url) for request in requests] == [
        "https://learn.microsoft.com/start",
        STACK_OVERFLOW_URL,
    ]
    # The hop is resolved and address-checked again, exactly like any other approved destination.
    assert resolver.calls == [("learn.microsoft.com", 443), ("stackoverflow.com", 443)]


def test_a_redirect_out_of_the_page_host_to_another_host_is_refused() -> None:
    """Prove a redirect that leaves the page host is refused before the second request."""
    extractor, requests = extractor_for(
        lambda request: response(
            status=302, headers={"location": "https://example.com/questions/1"}
        )
    )
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request(STACK_OVERFLOW_URL))
    assert caught.value.kind is ExtractionRefusal.HOST_NOT_ALLOWED
    assert caught.value.details["field"] == "redirect"
    assert len(requests) == 1
    assert str(requests[0].url) == STACK_OVERFLOW_URL


# --------------------------------------------------------------------------------------------------
# Byte, time and media-type caps
# --------------------------------------------------------------------------------------------------


def test_a_response_over_the_byte_cap_is_refused_not_truncated() -> None:
    """Refuse a response whose declared body exceeds 2 MiB."""
    oversized = b"<html><body><main><p>" + b"a" * MAX_SOURCE_BYTES + b"</p></main></body></html>"
    extractor, requests = extractor_for(lambda request: response(oversized))
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request())
    assert caught.value.kind is ExtractionRefusal.TOO_LARGE
    assert caught.value.details["limit"] == MAX_SOURCE_BYTES
    assert len(requests) == 1


def test_a_lying_content_length_still_reaches_the_streaming_byte_cap() -> None:
    """Refuse a body that crosses 2 MiB while the response declares a shorter length."""
    oversized = b"<html><body><main><p>" + b"a" * MAX_SOURCE_BYTES + b"</p></main></body></html>"
    extractor, requests = extractor_for(
        lambda request: response(oversized, headers={"content-length": "10"})
    )
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request())
    assert caught.value.kind is ExtractionRefusal.TOO_LARGE
    assert caught.value.details["limit"] == MAX_SOURCE_BYTES
    assert len(requests) == 1


def test_a_fetch_reaching_the_time_cap_is_refused() -> None:
    """Refuse a fetch whose injected clock reaches 30 seconds while the body is read."""
    clock = StepClock((0.0, 0.0, MAX_FETCH_SECONDS))
    extractor, requests = extractor_for(lambda request: response(learn_page()), clock=clock)
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request())
    assert caught.value.kind is ExtractionRefusal.TIMEOUT
    assert caught.value.details["limit"] == int(MAX_FETCH_SECONDS)
    assert len(requests) == 1


def test_a_slow_handler_cannot_exceed_the_time_cap() -> None:
    """Refuse a fetch whose handler advances the clock past the cap."""
    clock = FakeClock()

    def responder(request: httpx.Request) -> httpx.Response:
        """Advance the synthetic clock before returning a page."""
        clock.value = MAX_FETCH_SECONDS + 1.0
        return response(learn_page())

    extractor, requests = extractor_for(responder, clock=clock)
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request())
    assert caught.value.kind is ExtractionRefusal.TIMEOUT
    assert len(requests) == 1


def test_one_transient_retry_recovers_a_transient_status() -> None:
    """Prove exactly one retry turns a 503 into a usable source."""
    calls = {"count": 0}

    def responder(request: httpx.Request) -> httpx.Response:
        """Fail once with a transient status, then answer the page."""
        calls["count"] += 1
        if calls["count"] == 1:
            return response(status=503)
        return response(learn_page())

    extractor, requests = extractor_for(responder)
    result = extractor.extract(extraction_request())
    assert result.mode is ExtractionMode.FULL
    assert result.text
    assert calls["count"] == 2
    assert len(requests) == 2


def test_only_one_transient_retry_is_made() -> None:
    """Prove a permanently failing source is requested twice, never three times."""
    extractor, requests = extractor_for(lambda request: response(status=503))
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request())
    assert caught.value.kind is ExtractionRefusal.HTTP_STATUS
    assert len(requests) == 2


@pytest.mark.parametrize("status", [400, 403, 404, 429, 500, 501])
def test_a_permanent_or_rate_limited_status_is_not_retried(status: int) -> None:
    """Prove only 502, 503 and 504 are retried; a client error or rate limit is reported at once.

    Args:
        status: Non-success status the source returns.
    """
    extractor, requests = extractor_for(lambda request: response(status=status))
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request())
    assert caught.value.kind is ExtractionRefusal.HTTP_STATUS
    assert len(requests) == 1


def test_a_partial_content_response_is_refused() -> None:
    """Refuse a 206 response rather than cite a slice the server did not present as whole."""
    extractor, requests = extractor_for(lambda request: response(learn_page(), status=206))
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request())
    assert caught.value.kind is ExtractionRefusal.HTTP_STATUS
    assert len(requests) == 1


def test_a_connection_failure_is_retried_once_and_then_typed() -> None:
    """Map a transport failure that survives its one retry to a typed refusal."""

    def responder(request: httpx.Request) -> httpx.Response:
        """Raise a synthetic connection failure for every attempt."""
        raise httpx.ConnectError("synthetic connection failure", request=request)

    extractor, requests = extractor_for(responder)
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request())
    assert caught.value.kind is ExtractionRefusal.TRANSPORT_FAILURE
    assert len(requests) == 2


def test_a_read_timeout_is_retried_once_and_then_typed() -> None:
    """Map a read timeout that survives its one retry to a typed refusal."""

    def responder(request: httpx.Request) -> httpx.Response:
        """Raise a synthetic read timeout for every attempt."""
        raise httpx.ReadTimeout("synthetic read timeout", request=request)

    extractor, requests = extractor_for(responder)
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request())
    assert caught.value.kind is ExtractionRefusal.TIMEOUT
    assert len(requests) == 2


@pytest.mark.parametrize(
    "content_type",
    [None, "application/json", "text/plain", "application/octet-stream"],
)
def test_an_unexpected_or_missing_content_type_is_a_typed_refusal(
    content_type: str | None,
) -> None:
    """Refuse a response that does not declare an allowed HTML media type.

    Args:
        content_type: Media type the response declares, or `None` to omit it.
    """
    extractor, requests = extractor_for(
        lambda request: response(learn_page(), content_type=content_type)
    )
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request())
    assert caught.value.kind is ExtractionRefusal.UNSUPPORTED_CONTENT_TYPE
    assert caught.value.details["field"] == "content-type"
    assert len(requests) == 1


def test_xhtml_content_type_is_accepted() -> None:
    """Prove the second allowlisted media type parses through the same selector."""
    extractor, _ = extractor_for(
        lambda request: response(learn_page(), content_type="application/xhtml+xml")
    )
    result = extractor.extract(extraction_request())
    assert result.mode is ExtractionMode.FULL
    assert result.text and "First synthetic paragraph." in result.text


def test_an_undecodable_body_is_a_typed_refusal() -> None:
    """Refuse bytes that are not valid in their declared charset instead of replacing characters."""
    extractor, requests = extractor_for(
        lambda request: response(b"\xff\xfe\x00synthetic", content_type="text/html; charset=utf-8")
    )
    with pytest.raises(ExtractionError) as caught:
        extractor.extract(extraction_request())
    assert caught.value.kind is ExtractionRefusal.UNDECODABLE
    assert len(requests) == 1


def test_a_declared_charset_is_honoured() -> None:
    """Decode a legacy charset strictly so citation text is the source's own text."""
    body = (
        "<html><head><title>Café guide</title></head><body><main>"
        "<h1>Café guide</h1><p>Résumé of the synthetic example.</p>"
        "</main></body></html>"
    ).encode("iso-8859-1")
    extractor, _ = extractor_for(
        lambda request: response(body, content_type="text/html; charset=iso-8859-1")
    )
    result = extractor.extract(extraction_request())
    assert result.title == "Café guide"
    assert result.text == "Café guide\n\nRésumé of the synthetic example."


# --------------------------------------------------------------------------------------------------
# Per-host selectors, generic fallback and metadata-only
# --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "body", "expected_title", "expected_text"),
    [
        (
            "learn.microsoft.com",
            "<html><body><nav>Site navigation</nav><main><h1>Learn guide</h1>"
            "<p>Learn explanation.</p></main></body></html>",
            "Learn guide",
            "Learn guide\n\nLearn explanation.",
        ),
        (
            "developer.mozilla.org",
            "<html><body><nav>Site navigation</nav><main><article><h1>MDN guide</h1>"
            "<p>MDN explanation.</p></article></main></body></html>",
            "MDN guide",
            "MDN guide\n\nMDN explanation.",
        ),
        (
            "en.wikipedia.org",
            '<html><body><nav>Site navigation</nav><h1 id="firstHeading">Wiki article</h1>'
            '<div id="mw-content-text"><p>Wiki explanation.</p></div></body></html>',
            "Wiki article",
            "Wiki explanation.",
        ),
        (
            "api.stackexchange.com",
            '<html><body><nav>Site navigation</nav><div class="js-post-body">'
            "<h1>Stack Overflow answer</h1><p>Stack explanation.</p></div></body></html>",
            "Stack Overflow answer",
            "Stack Overflow answer\n\nStack explanation.",
        ),
    ],
)
def test_each_per_host_selector_extracts_main_content_and_excludes_navigation(
    host: str,
    body: str,
    expected_title: str,
    expected_text: str,
) -> None:
    """Prove each approved host gets its own main-content boundary.

    Args:
        host: Approved host to request.
        body: Synthetic page shaped like the publisher's markup.
        expected_title: Title the selector must find.
        expected_text: Text the selector must produce.
    """
    extractor, requests = extractor_for(lambda request: response(body))
    result = extractor.extract(extraction_request(f"https://{host}/synthetic"))
    assert result.mode is ExtractionMode.FULL
    assert result.reason is None
    assert result.title == expected_title
    assert result.publisher == DEFAULT_HOST_RIGHTS[host].publisher
    assert result.text == expected_text
    assert "Site navigation" not in expected_text
    assert_exact_spans(result)
    assert len(requests) == 1


@pytest.mark.parametrize("locator", [STACK_OVERFLOW_URL, STACK_OVERFLOW_WWW_URL])
def test_the_stack_overflow_page_host_is_admitted_and_extracts_its_post_body(
    locator: str,
) -> None:
    """Prove an HTTPS Stack Overflow page and its `www` form are fetched and extracted.

    Args:
        locator: Admitted page-host locator naming the synthetic question.
    """
    host = locator.removeprefix("https://").split("/", 1)[0]
    resolver = AddressBook()
    extractor, requests = extractor_for(
        lambda request: response(stack_overflow_page()), resolver=resolver
    )
    result = extractor.extract(extraction_request(locator))
    assert result.mode is ExtractionMode.FULL
    assert result.reason is None
    assert result.is_metadata_only is False
    assert result.title == "Synthetic async question"
    assert result.publisher == "Stack Overflow"
    assert result.locator == locator
    assert result.snapshot.extraction_status == "extracted"
    assert result.text == (
        "First synthetic post paragraph.\n\n"
        "Second synthetic post paragraph.\n\n"
        "await fetchSynthetic();"
    )
    # Chrome outside `.js-post-body` is never part of the quote.
    assert "Synthetic site header" not in result.text
    assert "Site navigation" not in result.text
    assert "Related questions sidebar" not in result.text
    assert "Site footer" not in result.text
    assert_exact_spans(result)
    assert resolver.calls == [(host, 443)]
    assert len(requests) == 1
    assert str(requests[0].url) == locator


def test_the_page_host_rights_stay_citation_only_with_attribution() -> None:
    """Prove the admitted page hosts keep citation-only reuse and a stated attribution."""
    for host in ("stackoverflow.com", "www.stackoverflow.com"):
        rights = DEFAULT_HOST_RIGHTS[host]
        assert rights.profile is SelectorProfile.STACK_OVERFLOW
        assert rights.reuse is PassageReuse.CITATION_ONLY
        assert rights.reuse.allows_redistribution is False
        assert rights.licence
    extractor, _ = extractor_for(lambda request: response(stack_overflow_page()))
    result = extractor.extract(extraction_request(STACK_OVERFLOW_URL))
    assert result.reuse is PassageReuse.CITATION_ONLY
    assert result.reuse.allows_redistribution is False
    assert result.snapshot.reuse_policy is SourceReusePolicy.PERMITTED
    assert "Synthetic async question" in result.attribution
    assert "Stack Overflow" in result.attribution
    assert "CC BY-SA 4.0" in result.attribution


def test_a_metadata_only_rights_override_still_gates_the_page_host() -> None:
    """Prove a reviewed metadata-only override on the page host suppresses every excerpt."""
    rights = {
        "stackoverflow.com": HostRights(
            publisher="Stack Overflow",
            licence="Synthetic licence, not reviewed for reuse",
            reuse=PassageReuse.METADATA_ONLY,
            profile=SelectorProfile.STACK_OVERFLOW,
        )
    }
    extractor, _ = extractor_for(lambda request: response(stack_overflow_page()), rights=rights)
    result = extractor.extract(extraction_request(STACK_OVERFLOW_URL))
    assert_metadata_only(result, ExtractionReason.RIGHTS_METADATA_ONLY)
    assert result.snapshot.access_state is SourceAccessState.AVAILABLE
    assert result.licence == "Synthetic licence, not reviewed for reuse"
    assert "First synthetic post paragraph." not in result.attribution


def test_the_selected_container_is_not_treated_as_its_own_chrome() -> None:
    """Prove a selected main container survives a class token that marks chrome deeper down."""
    body = (
        '<html><body><main class="content-header"><h1>Root guide</h1>'
        "<p>Root body text.</p></main></body></html>"
    )
    extractor, _ = extractor_for(lambda request: response(body), allow_brave=True)
    result = extractor.extract(
        extraction_request("https://api.search.brave.com/res/v1/web/search?q=synthetic")
    )
    assert result.text == "Root guide\n\nRoot body text."
    assert result.mode is ExtractionMode.HEURISTIC


def test_script_and_navigation_content_are_excluded_from_the_text() -> None:
    """Prove script text, sidebar text and navigation text never become a citation."""
    body = (
        "<html><body><main><h1>Synthetic guide</h1>"
        "<script>const secret = 'script text';</script>"
        '<div class="sidebar"><p>Sidebar text.</p></div>'
        "<nav><p>Navigation text.</p></nav>"
        "<p>Main <strong>body</strong> text.</p>"
        "</main></body></html>"
    )
    extractor, _ = extractor_for(lambda request: response(body))
    result = extractor.extract(extraction_request())
    assert result.text == "Synthetic guide\n\nMain body text."
    assert "script text" not in (result.text or "")
    assert "Sidebar text." not in (result.text or "")
    assert "Navigation text." not in (result.text or "")


def test_the_generic_fallback_marks_an_unknown_allowlisted_host_as_heuristic() -> None:
    """Prove the optional Brave host uses the generic fallback and reports it as heuristic."""
    body = (
        "<html><body><nav>Site navigation</nav><main><h1>Brave result</h1>"
        "<p>Brave explanation.</p></main></body></html>"
    )
    extractor, _ = extractor_for(lambda request: response(body), allow_brave=True)
    result = extractor.extract(
        extraction_request("https://api.search.brave.com/res/v1/web/search?q=synthetic")
    )
    assert result.mode is ExtractionMode.HEURISTIC
    assert result.is_heuristic is True
    assert result.reason is ExtractionReason.GENERIC_FALLBACK
    assert result.snapshot.extraction_status == "heuristic"
    assert result.text == "Brave result\n\nBrave explanation."
    assert result.reuse is PassageReuse.CITATION_ONLY
    assert_exact_spans(result)


def test_a_missing_per_host_selector_degrades_to_metadata_only() -> None:
    """Prove a per-host profile never falls through to a generic guess."""
    body = (
        "<html><head><title>Learn fallback</title></head><body>"
        "<div><h1>Learn fallback</h1><p>Unstructured explanation.</p></div>"
        "</body></html>"
    )
    extractor, _ = extractor_for(lambda request: response(body))
    result = extractor.extract(extraction_request())
    assert_metadata_only(result, ExtractionReason.NO_MAIN_CONTENT)
    assert result.title == "Learn fallback"
    assert result.snapshot.access_state is SourceAccessState.UNAVAILABLE
    assert result.content_hash == raw_content_hash(body.encode("utf-8"))


def test_an_overflow_page_without_the_post_body_class_is_marked_heuristic() -> None:
    """Prove a page without `.js-post-body` uses the generic list and reports a weaker boundary."""
    body = stack_overflow_page_without_post_body()
    extractor, _ = extractor_for(lambda request: response(body))
    result = extractor.extract(extraction_request(STACK_OVERFLOW_URL))
    assert result.mode is ExtractionMode.HEURISTIC
    assert result.is_heuristic is True
    assert result.reason is ExtractionReason.GENERIC_FALLBACK
    assert result.snapshot.extraction_status == "heuristic"
    assert result.text == "Synthetic heuristic question\n\nHeuristic synthetic paragraph."
    # The boundary is the main region the page actually has: nothing is invented from the locator.
    assert "Site navigation" not in result.text
    assert "Related questions sidebar" not in result.text
    assert result.reuse is PassageReuse.CITATION_ONLY
    assert_exact_spans(result)


def test_an_overflow_page_without_post_body_or_main_content_is_metadata_only() -> None:
    """Prove the fallback degrades to metadata-only instead of quoting page chrome."""
    body = (
        "<html><head><title>Synthetic empty question</title></head><body>"
        '<nav class="s-navigation">Site navigation</nav>'
        '<aside class="sidebar">Related questions sidebar</aside>'
        "</body></html>"
    )
    extractor, _ = extractor_for(lambda request: response(body))
    result = extractor.extract(extraction_request(STACK_OVERFLOW_URL))
    assert_metadata_only(result, ExtractionReason.NO_MAIN_CONTENT)
    assert result.title == "Synthetic empty question"
    assert result.snapshot.access_state is SourceAccessState.UNAVAILABLE
    assert result.content_hash == raw_content_hash(body.encode("utf-8"))


def test_metadata_only_rights_keep_metadata_and_never_quote_text() -> None:
    """Prove unreviewed or metadata-only rights keep provenance and drop every excerpt."""
    rights = {
        "learn.microsoft.com": HostRights(
            publisher="Microsoft Learn",
            licence="Synthetic licence, not reviewed for reuse",
            reuse=PassageReuse.METADATA_ONLY,
            profile=SelectorProfile.LEARN,
        )
    }
    body = learn_page("Rights-limited guide", "This text must not be excerpted.")
    extractor, _ = extractor_for(lambda request: response(body), rights=rights)
    result = extractor.extract(extraction_request())
    assert_metadata_only(result, ExtractionReason.RIGHTS_METADATA_ONLY)
    assert result.snapshot.access_state is SourceAccessState.AVAILABLE
    assert result.title == "Rights-limited guide"
    assert result.licence == "Synthetic licence, not reviewed for reuse"
    assert "Rights-limited guide" in result.attribution
    assert result.content_hash == raw_content_hash(body.encode("utf-8"))
    assert result.reason is not None
    assert "metadata" in result.reason.explanation


@pytest.mark.parametrize(
    ("extra_head", "extra_headers", "reason"),
    [
        (
            '<meta name="robots" content="noindex, nosnippet">',
            {},
            ExtractionReason.ROBOTS_NO_SNIPPET,
        ),
        (
            "",
            {"x-robots-tag": "noarchive"},
            ExtractionReason.ROBOTS_NO_SNIPPET,
        ),
        (
            '<meta name="googlebot" content="none">',
            {},
            ExtractionReason.ROBOTS_NO_SNIPPET,
        ),
    ],
)
def test_a_robots_directive_degrades_to_metadata_only(
    extra_head: str,
    extra_headers: Mapping[str, str],
    reason: ExtractionReason,
) -> None:
    """Prove a page or response that refuses indexing or a snippet yields no excerpt.

    Args:
        extra_head: Markup inserted into the page head.
        extra_headers: Response headers carrying a robots directive.
        reason: Expected closed reason.
    """
    body = learn_page("Robots-limited guide", "Not quotable.", extra_head=extra_head)
    extractor, _ = extractor_for(lambda request: response(body, headers=extra_headers))
    result = extractor.extract(extraction_request())
    assert_metadata_only(result, reason)
    assert result.snapshot.access_state is SourceAccessState.AVAILABLE


def test_a_missing_title_degrades_to_metadata_only() -> None:
    """Prove a page without a title keeps honest metadata instead of inventing a name."""
    body = "<html><body><main><p>Body without any title.</p></main></body></html>"
    extractor, _ = extractor_for(lambda request: response(body))
    result = extractor.extract(extraction_request())
    assert_metadata_only(result, ExtractionReason.NO_TITLE)
    assert result.title == "Microsoft Learn"
    assert result.snapshot.access_state is SourceAccessState.UNAVAILABLE


def test_an_empty_main_container_degrades_to_metadata_only() -> None:
    """Prove a selector that matches no readable text yields no passage."""
    body = (
        "<html><head><title>Empty guide</title></head><body><main>"
        "<nav>Only navigation</nav></main></body></html>"
    )
    extractor, _ = extractor_for(lambda request: response(body))
    result = extractor.extract(extraction_request())
    assert_metadata_only(result, ExtractionReason.NO_MAIN_CONTENT)
    assert result.title == "Empty guide"


def test_deeply_nested_malformed_html_degrades_to_metadata_only() -> None:
    """Prove a DOM deeper than the read bound yields metadata-only, never a partial passage."""
    depth = MAX_DOM_DEPTH + 20
    body = (
        "<html><head><title>Nested guide</title></head><body><main>"
        "<h1>Nested guide</h1>"
        + "<div>" * depth
        + "<p>Deep synthetic text.</p>"
        + "</div>" * depth
        + "</main></body></html>"
    )
    extractor, _ = extractor_for(lambda request: response(body))
    result = extractor.extract(extraction_request())
    assert_metadata_only(result, ExtractionReason.MALFORMED_HTML)
    assert result.snapshot.access_state is SourceAccessState.UNAVAILABLE


# --------------------------------------------------------------------------------------------------
# Exact spans, determinism and authority
# --------------------------------------------------------------------------------------------------


def test_spans_are_exact_slices_and_re_extraction_is_deterministic() -> None:
    """Prove exact spans, code-point offsets and a stable content hash for identical bytes."""
    body = (
        "<html><head><title>Exact guide</title></head><body><main>"
        "<h1>Exact guide</h1>"
        "<p>Naïve café text stays in one paragraph.</p>"
        "<p>Second paragraph with more detail.</p>"
        "<p>Third paragraph closes the example.</p>"
        "</main></body></html>"
    )
    first_extractor, first_requests = extractor_for(lambda request: response(body))
    second_extractor, second_requests = extractor_for(lambda request: response(body))
    first = first_extractor.extract(extraction_request())
    second = second_extractor.extract(extraction_request())
    assert first.mode is ExtractionMode.FULL
    assert first.spans_complete is True
    assert_exact_spans(first)
    assert first.text == second.text
    assert first.content_hash == second.content_hash
    assert first.spans == second.spans
    assert first.excerpts == (
        "Exact guide",
        "Naïve café text stays in one paragraph.",
        "Second paragraph with more detail.",
        "Third paragraph closes the example.",
    )
    # The multi-byte first paragraph proves offsets are code points, not UTF-8 bytes.
    first_paragraph = first.spans[1]
    assert first.text is not None
    assert first.text[first_paragraph.start : first_paragraph.end] == (
        "Naïve café text stays in one paragraph."
    )
    assert len(first_paragraph.excerpt) == first_paragraph.end - first_paragraph.start
    assert len(first_requests) == len(second_requests) == 1


@pytest.mark.parametrize("locator", [STACK_OVERFLOW_URL, STACK_OVERFLOW_WWW_URL])
def test_the_page_host_spans_are_exact_and_re_extraction_is_deterministic(
    locator: str,
) -> None:
    """Prove exact spans and an identical content hash when the page host is re-extracted.

    Args:
        locator: Admitted page-host locator naming the synthetic question.
    """
    body = stack_overflow_page(
        "Synthetic async question",
        "Naïve café paragraph stays one block.",
        "Second synthetic post paragraph.",
    )
    first_extractor, first_requests = extractor_for(lambda request: response(body))
    second_extractor, second_requests = extractor_for(lambda request: response(body))
    first = first_extractor.extract(extraction_request(locator))
    second = second_extractor.extract(extraction_request(locator))
    assert first.mode is ExtractionMode.FULL
    assert first.spans_complete is True
    assert_exact_spans(first)
    assert first.text == second.text
    assert first.content_hash == second.content_hash
    assert first.spans == second.spans
    assert first.excerpts == (
        "Naïve café paragraph stays one block.",
        "Second synthetic post paragraph.",
        "await fetchSynthetic();",
    )
    # The multi-byte paragraph proves the offsets are code points of the extracted text.
    multi_byte_span = first.spans[0]
    assert first.text is not None
    assert first.text[multi_byte_span.start : multi_byte_span.end] == (
        "Naïve café paragraph stays one block."
    )
    assert len(multi_byte_span.excerpt) == multi_byte_span.end - multi_byte_span.start
    assert len(first_requests) == len(second_requests) == 1


def test_the_span_budget_is_reported_as_an_explicit_limit() -> None:
    """Prove a page over the span budget keeps its text but reports an incomplete span set."""
    paragraphs = [f"Paragraph {index}." for index in range(MAX_SPANS_PER_SOURCE + 10)]
    body = learn_page("Long guide", *paragraphs)
    extractor, _ = extractor_for(lambda request: response(body))
    result = extractor.extract(extraction_request())
    assert result.mode is ExtractionMode.FULL
    assert result.reason is ExtractionReason.SPAN_LIMIT
    assert result.spans_complete is False
    assert len(result.spans) == MAX_SPANS_PER_SOURCE
    assert result.text is not None
    assert result.text.count("Paragraph ") == len(paragraphs)
    assert result.spans[-1].end < len(result.text)
    assert_exact_spans(result)


def test_the_request_carries_no_cookie_or_authorization_and_no_cookie_crosses_a_redirect() -> None:
    """Prove no ambient authority is sent and a response cookie never reaches the next hop."""
    second_headers: dict[str, str] = {}

    def responder(request: httpx.Request) -> httpx.Response:
        """Set a cookie on the first hop and record the second hop's headers."""
        if request.url.path == "/start":
            return response(
                status=302,
                headers={
                    "location": "/final",
                    "set-cookie": "synthetic_session=must-not-travel; Path=/",
                },
            )
        second_headers.update(request.headers)
        return response(learn_page())

    extractor, requests = extractor_for(responder)
    extractor.extract(extraction_request("https://learn.microsoft.com/start"))
    assert len(requests) == 2
    for request in requests:
        assert "cookie" not in request.headers
        assert "authorization" not in request.headers
        assert "proxy-authorization" not in request.headers
        assert request.headers["user-agent"] == USER_AGENT
        assert request.headers["accept-encoding"] == "identity"
        assert "text/html" in request.headers["accept"]
    assert "cookie" not in second_headers
    assert "authorization" not in second_headers
    assert REQUEST_HEADERS["User-Agent"] == USER_AGENT


def test_the_adapter_executes_no_script_or_shell_and_imports_no_browser() -> None:
    """Prove the adapter imports no browser, process runner or network client beyond httpx."""
    imports = imported_roots(ADAPTER_MODULE_PATH)
    assert imports.isdisjoint(ADAPTER_FORBIDDEN_IMPORTS)
    assert called_names(ADAPTER_MODULE_PATH).isdisjoint(FORBIDDEN_CALLS)


def test_the_port_stays_transport_free_and_parser_free() -> None:
    """Prove the policy module imports no network, parser or filesystem dependency."""
    imports = imported_roots(PORT_MODULE_PATH)
    assert imports.isdisjoint(PORT_FORBIDDEN_IMPORTS)
    assert called_names(PORT_MODULE_PATH).isdisjoint(FORBIDDEN_CALLS)
