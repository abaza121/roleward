"""The transport-free job-source acquisition seam the engine depends on.

Engine Spec section 4.2 lets `ingest_source` accept an authorised file, text or URL and return
"paste fallback for inaccessible or scanned sources", and PRD US-02 repeats that a failed URL fetch
offers manual paste while the rest of the form survives. This module is the URL half of that seam
and nothing else: one locator goes in, and either the source text it resolved to comes back with
the canonical locator, the retrieval date and the byte count, or the caller receives one typed
refusal it can turn into paste fallback.

Independence
------------
The port knows nothing about a model, a prompt, storage, scope or a web framework. It imports only
the standard library, `roleward.engine.contracts` and the D-06 error model, and it deliberately has
no dependency on `roleward.engine.ports.model_gateway`: acquiring source text and generating a
proposal are separate failure domains, so a refused fetch can never be reported as model behaviour.
The port also carries no retry, no cookie jar, no credential and no cache — one call is one attempt,
and the caller decides what happens next.

What this milestone resolves
----------------------------
I1 ships frozen synthetic fixtures only (plan section 5 "Acquisition and live spike", option A).
The fixture adapter resolves the fixtures it ships and refuses every other locator; an unknown
locator is a NOT_FOUND-class refusal, never a live fetch. Operational transport — DNS, TLS, an
egress allowlist, timeouts, content-type checks — stays with I1-01/S2-01 mechanics and L1-01, and is
a documented operator prerequisite rather than something this port pretends to provide.

The fetch policy this module fixes
----------------------------------
Three rules belong to the fetch contract rather than to one replaceable adapter, so they live here
and every adapter calls them instead of restating them:

* **https only.** `http`, `file`, `ftp`, `data`, `javascript` and a schemeless or relative input are
  refused before any transport is consulted; a locator carrying credentials is refused too, because
  a password must never travel inside a source locator.
* **Public destinations only.** A redirect is a second destination, so every hop — the first
  included — must be an https locator whose host is a public internet name or address. Loopback,
  private, link-local, shared and unspecified ranges, the cloud metadata addresses and names, and
  local-only suffixes are refused before any content is returned (Engine Spec T23; ADR-004 D-06 for
  the typed refusal).
* **A byte ceiling.** Returned text is at most `MAX_FETCHED_TEXT_BYTES` of UTF-8 — the same 128 KiB
  the CP7 upload policy pins for private text (plan section 5 "Input formats and safety", I1.02).
  Oversize content is refused, never truncated, because truncation would silently change the
  document the learner later cites.

Refusals and paste fallback
---------------------------
`SourceAcquisitionError` carries one closed `AcquisitionRefusal` kind and the D-06 code that kind
maps to, so a caller switches on a value rather than on an exception string. No refusal carries the
locator or any fetched text: the safe `message` names the rule, and `details` holds only D-06's
allowlisted keys (`field`, `limit`). Nothing here logs page content.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Final, Protocol, runtime_checkable
from urllib.parse import SplitResult, urlsplit, urlunsplit

from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.sources import normalise_source_text
from roleward.engine.runtime.errors import ErrorDetails, ProviderFailure

#: The one scheme a locator may use (plan section 5; Engine Spec section 4 step 5 "permitted
#: HTTP(S) resources" restricted to the transportable half, since plain HTTP cannot be authenticated
#: or protected in transit).
ALLOWED_SCHEME: Final[str] = "https"

#: Encoding of the stored text and of the byte count a fetch reports.
TEXT_ENCODING: Final[str] = "utf-8"

#: Ceiling for one fetched source text, in UTF-8 bytes.
#:
#: It equals I1.02's `MAX_INPUT_TEXT_BYTES`, because a fetched job text is ingested through the same
#: private-text path: a fetch may not return what the ingest boundary would refuse. A test pins the
#: two constants together so the numbers cannot drift apart.
MAX_FETCHED_TEXT_BYTES: Final[int] = 128 * 1024

#: Host names that reach the local machine only.
LOOPBACK_HOSTNAMES: Final[frozenset[str]] = frozenset(
    {"localhost", "ip6-localhost", "ip6-loopback"}
)

#: Documented cloud metadata names. Their addresses are refused by the address rules as well; a
#: name is listed because it resolves to those addresses only and must not be reached even when a
#: resolver treats it as public.
METADATA_HOSTNAMES: Final[frozenset[str]] = frozenset(
    {
        "metadata",
        "metadata.google.internal",
        "instance-data.ec2.internal",
        "metadata.azure.internal",
    }
)

#: Reserved suffixes that name a local or private zone rather than a public registrable domain:
#: mDNS `.local`, the private-use `.internal` and `.home.arpa`, and the `.localhost` special-use
#: domain (RFC 6761/8375/6762).
LOCAL_NAME_SUFFIXES: Final[tuple[str, ...]] = (".localhost", ".local", ".internal", ".home.arpa")

#: Grammar of one ASCII DNS name. An operational adapter encodes an internationalised name first.
_HOSTNAME_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^(?!-)[a-z0-9-]{1,63}(?<!-)(\.(?!-)[a-z0-9-]{1,63}(?<!-))*$"
)

#: Hosts made only of digits and dots: a non-canonical IPv4 spelling such as `0177.0.0.1` or
#: `2130706433`, which some resolvers read as `127.0.0.1`, or plain nonsense. Never a public name.
_NUMERIC_HOST_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[0-9.]+$")

#: Safe text an unsupported locator refusal carries; it names the rule, never the locator.
UNSUPPORTED_LOCATOR_MESSAGE: Final[str] = (
    "only an https locator with a host and no embedded credentials can be fetched"
)

#: Safe text an unsafe-destination refusal carries (Engine Spec T23).
UNSAFE_DESTINATION_MESSAGE: Final[str] = (
    "the locator does not name a public internet destination; loopback, private, link-local, "
    "shared and metadata addresses and local-only names are refused"
)

#: Safe text a refusal that is about a host's shape rather than its range carries.
INVALID_HOST_MESSAGE: Final[str] = (
    "the locator's host is neither an IP address nor a valid DNS name, so it cannot be fetched"
)


class AcquisitionRefusal(StrEnum):
    """Closed set of reasons one locator yields no source text (plan I1.05, Engine Spec T23).

    Every member means "no content; offer paste fallback", so a caller may ignore the reason and
    fall back for all of them. The detail is for the learner-facing explanation and for tests, not
    for control flow that would need to compare strings: the value is a `StrEnum` member.

    Attributes:
        UNKNOWN_LOCATOR: Nothing is saved for this locator. In this milestone an unfrozen URL is
            this case, and it is reported with `NOT_FOUND` so the adapter never turns a miss into a
            live fetch (plan section 5, option A).
        UNSUPPORTED_LOCATOR: The locator itself is not fetchable: a scheme other than `https`, a
            missing host, a malformed authority such as an unclosed IPv6 bracket or a non-numeric
            port, or embedded credentials.
        UNSAFE_DESTINATION: A destination the fetch policy refuses — a private, loopback,
            link-local, shared or metadata address or name, a host with no valid DNS shape, a
            redirect that leaves `https`, or a chain that outlives its hop bound (Engine Spec
            T23).
        BLOCKED: The source was recorded as unreadable, for example behind a login or a rights
            refusal, so there is no saved content to use (LKRES section 5, section 7).
        OVERSIZE: The content is larger than `MAX_FETCHED_TEXT_BYTES`, which is refused rather than
            truncated.
    """

    UNKNOWN_LOCATOR = "unknown_locator"
    UNSUPPORTED_LOCATOR = "unsupported_locator"
    UNSAFE_DESTINATION = "unsafe_destination"
    BLOCKED = "blocked"
    OVERSIZE = "oversize"


#: D-06 code each refusal reports, so the HTTP layer maps an acquisition failure without a second
#: vocabulary. `NOT_FOUND` is fixed by the I1.05 contract for an unknown locator; `POLICY_REJECTED`
#: covers the two refusals of a request the fetch policy forbids; `SOURCE_UNAVAILABLE` is the
#: inaccessible-source code (Engine Spec section 4.1); oversize content fails the document contract
#: that I1.02 applies to every private text.
REFUSAL_CODES: Final[Mapping[AcquisitionRefusal, ErrorCode]] = MappingProxyType(
    {
        AcquisitionRefusal.UNKNOWN_LOCATOR: ErrorCode.NOT_FOUND,
        AcquisitionRefusal.UNSUPPORTED_LOCATOR: ErrorCode.POLICY_REJECTED,
        AcquisitionRefusal.UNSAFE_DESTINATION: ErrorCode.POLICY_REJECTED,
        AcquisitionRefusal.BLOCKED: ErrorCode.SOURCE_UNAVAILABLE,
        AcquisitionRefusal.OVERSIZE: ErrorCode.INVALID_DOCUMENT,
    }
)


class SourceAcquisitionError(ProviderFailure):
    """A locator yielded no source text, with a closed reason and the D-06 code it maps to.

    The class is the seam's single catch point: `except SourceAcquisitionError` is everything an
    `ingest_source` handler needs to offer paste fallback, and `kind` explains the refusal without
    parsing a message. Membership of the `ProviderFailure` family is deliberate — the surroundings
    could not supply the source — but `retryable` is False for every kind. Retrying the same locator
    cannot turn a refused scheme, an unsafe destination, a frozen blocked fixture or an oversize
    page into usable text, and claiming otherwise would send the learner round a pointless loop
    instead of to the paste path (PRD US-02).

    Attributes:
        kind: Closed reason the locator produced no text.
        code: D-06 code `REFUSAL_CODES` maps the kind to, so the API needs no second vocabulary.
        message: Safe summary naming the rule that refused; it never quotes the locator, a
            redirect target or any fetched text.
        details: Allowlisted D-06 facts only: `field` for a locator rule and `limit` for the
            ceiling. The locator itself is user input and is not copied here.
        retryable: Always False; see the paragraph above.
    """

    kind: AcquisitionRefusal

    def __init__(
        self,
        kind: AcquisitionRefusal,
        message: str,
        *,
        details: ErrorDetails | None = None,
    ) -> None:
        """Build one refusal from its closed kind, safe text and allowlisted details.

        Args:
            kind: Which of the closed refusal reasons happened.
            message: Safe summary text; it must not quote the locator or any fetched content.
            details: Optional D-06 facts, by default only `field` and `limit` are used here.

        Raises:
            ValueError: If `message` is empty or a detail key is outside D-06's allowlist, both of
                which are programmer errors at the raising site rather than domain outcomes.
        """
        super().__init__(REFUSAL_CODES[kind], message, details=details, retryable=False)
        self.kind = kind


@dataclass(frozen=True, slots=True)
class FetchedSource:
    """One locator's source text exactly as it was read, with the provenance a snapshot keeps.

    The value is what a caller saves: LKRES section 3's snapshot records the canonical locator, the
    fetched date and a content hash, and PRD US-02 requires a supplied URL to stay linked to a saved
    content snapshot and retrieval date. Construction is the invariant boundary — a `FetchedSource`
    always has a canonical https locator, non-empty text already in the offset space, a
    timezone-aware date and a byte count that agrees with the text and respects the ceiling — so no
    caller has to re-check a fetch.

    Attributes:
        locator: Canonical locator the text came from: the final hop of any redirect chain,
            stripped, with a lowercase scheme and host, and without a fragment. A value that is not
            already canonical is refused, so the recorded locator is exactly what a later refresh
            re-reads.
        text: The source text: non-empty, LF line endings, untrimmed and otherwise exactly as the
            transport decoded it. Offsets and excerpts address this string.
        fetched_at: Retrieval time the transport recorded, timezone-aware. It is never a clock read
            by this port: a frozen fixture replays the date it was captured with, so a fixture
            manifest hashes identically on every run.
        byte_count: Size of `text` as UTF-8 bytes; equal to the count the ceiling is enforced
            against and to the size I1.02's ingest boundary sees.
    """

    locator: str
    text: str
    fetched_at: datetime
    byte_count: int

    def __post_init__(self) -> None:
        """Prove the fetched value is storable before any caller treats it as a snapshot.

        Raises:
            ValueError: If the locator is not already canonical, the text is empty, still carries a
                carriage return, has no UTF-8 encoding or exceeds the ceiling, the date is naive,
                or `byte_count` disagrees with the text. Each case is a programmer error in the
                adapter that built the value, not a learner-facing outcome.
        """
        try:
            canonical = canonical_locator(self.locator)
        except SourceAcquisitionError as error:
            raise ValueError("a fetched source needs an https locator with a host") from error
        if canonical != self.locator:
            raise ValueError(
                "a fetched source locator must be canonical: strip it, lowercase the scheme and "
                "host, and drop any fragment"
            )
        # An empty document is not a source: there is nothing to snapshot, span or cite.
        if not self.text:
            raise ValueError("a fetched source needs non-empty text")
        # Line endings are checked through the contract's one normaliser, so adapters cannot drift.
        if normalise_source_text(self.text) != self.text:
            raise ValueError(
                "fetched text must already carry LF line endings; normalise it once before "
                "returning so offsets cannot drift"
            )
        try:
            stored_bytes = self.text.encode(TEXT_ENCODING)
        except UnicodeEncodeError as error:
            raise ValueError(
                "fetched text carries a lone surrogate and has no UTF-8 encoding"
            ) from error
        if len(stored_bytes) > MAX_FETCHED_TEXT_BYTES:
            raise ValueError(
                f"fetched text is {len(stored_bytes)} bytes of UTF-8 but the ceiling is "
                f"{MAX_FETCHED_TEXT_BYTES}; refuse oversize content instead of truncating it"
            )
        if self.byte_count != len(stored_bytes):
            raise ValueError(
                f"byte_count {self.byte_count} disagrees with the {len(stored_bytes)} bytes of the "
                "stored text"
            )
        if self.fetched_at.utcoffset() is None:
            raise ValueError(
                "fetched_at must carry a timezone so a freshness horizon can compare it"
            )


@runtime_checkable
class SourceAcquisition(Protocol):
    """What the engine requires from any job-source acquisition backend.

    Implementations live behind this protocol so the frozen fixture adapter and a future
    operational transport stay interchangeable. An implementation resolves one locator at a time:
    no retry loop, no cookie, no credential and no cache. Returned text is untrusted data (ADR-004
    D-06; Engine Spec section 10): nothing inside it may widen permissions, and it is never logged.
    """

    def fetch(self, locator: str) -> FetchedSource:
        """Read one locator into the text a snapshot will keep.

        Args:
            locator: Locator submitted by the caller, for example an https job-advert URL. It is
                untrusted input: it selects a source and never grants access to one.

        Returns:
            The source text with its canonical locator, the retrieval date and the UTF-8 byte count.

        Raises:
            SourceAcquisitionError: When no source text can be returned. `kind` is one of
                `AcquisitionRefusal`; the caller turns every kind into paste fallback and keeps the
                rest of the form intact (PRD US-02). No refusal carries the locator or fetched text.
        """
        ...


def canonical_locator(locator: str) -> str:
    """Validate one locator against the fetch contract and return its canonical form.

    Canonical means: surrounding whitespace removed, scheme and host lowercased, the path and query
    preserved exactly, and no fragment — a fragment never reaches a server, so it is not part of the
    locator a snapshot records. Nothing else is normalised, so two locators that differ in their
    path stay different sources rather than being silently merged.

    Args:
        locator: Locator a learner supplied or a redirect named.

    Returns:
        The canonical https locator.

    Raises:
        SourceAcquisitionError: With kind `UNSUPPORTED_LOCATOR` when the locator is empty, is not
            `https`, has no host, has a malformed host or port, or carries a username or password.
    """
    canonical, _ = _canonical_and_host(locator)
    return canonical


def require_public_destination(locator: str) -> str:
    """Validate one locator and refuse any destination that is not a public internet host.

    This is the T23 gate: it runs on the first locator and on every redirect target, before a
    transport is asked for content, so an unsafe destination is refused rather than fetched.

    Args:
        locator: Locator to check, either the submitted one or one hop of a redirect chain.

    Returns:
        The canonical locator, as `canonical_locator` returns it.

    Raises:
        SourceAcquisitionError: With kind `UNSUPPORTED_LOCATOR` for a locator that is not https, has
            no host or carries credentials, and kind `UNSAFE_DESTINATION` for a host that is a
            private, loopback, link-local, shared, unspecified, multicast or documentation address,
            a metadata name, a local-only name, a single-label name, a numeric-only spelling that a
            resolver could read as an address, or not a DNS name at all.
    """
    canonical, host = _canonical_and_host(locator)
    refusal_message = _destination_refusal_message(host)
    if refusal_message is not None:
        raise SourceAcquisitionError(
            AcquisitionRefusal.UNSAFE_DESTINATION, refusal_message, details={"field": "locator"}
        )
    return canonical


def is_public_destination(host: str) -> bool:
    """Report whether one host, as an address literal or a name, may be fetched.

    Args:
        host: Host part of a canonical locator, with IPv6 brackets already removed.

    Returns:
        True when an address literal is globally routable and unicast, or a name is a plausible
        public DNS name that is not a documented local or metadata name. A name is *presumed*
        public: only a resolver can prove it, which is why an operational adapter re-checks every
        resolved address.
    """
    return _destination_refusal_message(host) is None


def _destination_refusal_message(host: str) -> str | None:
    """Classify one host as a permitted destination or a refused one.

    Args:
        host: Host part of a canonical locator, with IPv6 brackets already removed.

    Returns:
        `None` when the host may be fetched, otherwise the safe refusal text for the rule it broke:
        an address or name outside the public internet, or a host with no valid DNS shape.
    """
    name = host.rstrip(".").lower()
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return None if _is_public_name(name) else _refusal_message(name)
    # Metadata, loopback, private, link-local, shared (100.64/10) and documentation ranges are all
    # not global, so one check covers every reserved unicast address family. A multicast group is
    # reported global by `ipaddress` yet is never a fetchable HTTP destination, so it is refused
    # separately rather than by the range check.
    if address.is_global and not address.is_multicast:
        return None
    return UNSAFE_DESTINATION_MESSAGE


def _is_public_name(name: str) -> bool:
    """Report whether one host name may be fetched without resolving it.

    Args:
        name: Lowercased host name with any trailing dot removed.

    Returns:
        True only for a multi-label ASCII DNS name outside the loopback, metadata and local-only
        lists. A single-label or numeric-only host is refused because a resolver may read it as a
        local search-domain name or as an alternative address spelling, neither of which is proof
        of a public destination.
    """
    if name in LOOPBACK_HOSTNAMES or name in METADATA_HOSTNAMES:
        return False
    if name.endswith(LOCAL_NAME_SUFFIXES):
        return False
    if "." not in name or _NUMERIC_HOST_PATTERN.fullmatch(name) is not None:
        return False
    return _HOSTNAME_PATTERN.fullmatch(name) is not None


def _refusal_message(name: str) -> str:
    """Return the refusal text for a host that did not pass the name rules.

    Args:
        name: Lowercased host name with any trailing dot removed.

    Returns:
        The DNS-shape message for a host that is not a valid name at all, otherwise the unsafe
        destination message: the shape check must not blame loopback rules for a typo.
    """
    if _HOSTNAME_PATTERN.fullmatch(name) is None:
        return INVALID_HOST_MESSAGE
    return UNSAFE_DESTINATION_MESSAGE


def _canonical_and_host(locator: str) -> tuple[str, str]:
    """Parse one locator, apply the shape rules and return its canonical form with its host.

    Args:
        locator: Locator a learner supplied or a redirect named.

    Returns:
        The canonical locator and its lowercased host, which may be an address literal.

    Raises:
        SourceAcquisitionError: With kind `UNSUPPORTED_LOCATOR` for an empty locator, a malformed
            one, a scheme other than `https`, a missing host, or embedded credentials.
    """
    candidate = locator.strip()
    try:
        parts: SplitResult = urlsplit(candidate)
        host = parts.hostname
        port = parts.port
    except ValueError as error:
        # A malformed authority, for example an unclosed IPv6 bracket or a non-numeric port.
        raise _unsupported_locator() from error
    if parts.scheme != ALLOWED_SCHEME or not host:
        raise _unsupported_locator()
    if parts.username is not None or parts.password is not None:
        raise _unsupported_locator()
    # Rebuilt rather than string-edited so the recorded authority is exactly host plus port.
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc = f"{netloc}:{port}"
    return urlunsplit((ALLOWED_SCHEME, netloc, parts.path, parts.query, "")), host


def _unsupported_locator() -> SourceAcquisitionError:
    """Build the refusal for a locator the fetch contract does not accept.

    Returns:
        The failure to raise at the call site, so each shape check reads as one statement.
    """
    return SourceAcquisitionError(
        AcquisitionRefusal.UNSUPPORTED_LOCATOR,
        UNSUPPORTED_LOCATOR_MESSAGE,
        details={"field": "locator"},
    )
