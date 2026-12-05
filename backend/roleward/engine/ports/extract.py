"""The safe public-content extraction seam the engine depends on.

LKRES section 4 step 5 requires the research pipeline to "fetch only permitted HTTP(S) resources
via safe extractor", reject unsafe redirects, private networks, oversized payloads, access-control
bypass and unsupported content types, and extract text with heading or page locators. Section 5
names the helper `fetch_extract_source` and its result: "actual snapshot, spans, extraction and
reuse status". This module is that seam and only that seam: one approved locator goes in, and
either the pinned metadata with exact citation spans comes back, or the caller receives one typed
refusal it can report as an unavailable source.

The rules this module fixes
---------------------------
The safety rules belong to the port rather than to one replaceable adapter, so every adapter applies
the same policy instead of restating it:

* **HTTPS only.** A plain-`http`, `file`, `ftp`, `data`, `javascript`, schemeless or relative
  locator is refused before a transport is consulted (plan section 7.6).
* **An exact host allowlist.** Only Microsoft Learn, MDN, Wikipedia and the Stack Exchange API are
  approved. `api.search.brave.com` is optional and is allowed only when the caller states that the
  optional Brave key is configured. A subdomain is a different host and is refused; nothing is
  guessed by suffix.
* **Address checks.** A host is resolved before a connection and every resolved address must be
  global unicast and outside the loopback, private, link-local, shared and multicast ranges. The
  cloud metadata addresses are refused explicitly as well. Every redirect target is revalidated by
  the same rule, and the redirect chain is capped.
* **Caps, not truncation.** One source is at most 2 MiB and one fetch is at most 30 seconds. A
  response that reaches either cap is refused whole, because truncating it would silently change
  the document a learner later cites (Engine Spec section 4.4 "no silent truncation").
* **No ambient authority.** A fetch carries no cookie, no credential and no authorisation header,
  follows no redirect automatically and runs no script, browser or shell.
* **Citation-only output.** The snapshot is not a redistribution copy. `ExtractedSource` carries the
  attribution and the licence beside the exact text and spans, and a source whose rights or
  extraction are uncertain is metadata-only with no text, no span and no invented excerpt
  (IDD section 4.3; LKRES section 4 step 7).

Pinned snapshots and exact spans
--------------------------------
`ExtractionRequest` supplies the application-issued `source:<uuid7>` identifier, the snapshot
version and the applicability statement. Identity is minted by the application, never by this port
or by an adapter, so extraction cannot create an authoritative record on its own. `ExtractedSource`
returns a `SourceSnapshot` from `roleward.engine.contracts.sources` together with the normalised
text and `SourceSpan` values whose excerpts are exact slices of that text. `ExtractedSource`
re-proves the citation invariant when it is constructed: every span names the same snapshot, is
ordered and non-overlapping, and `text[start:end]` equals the excerpt. Re-extracting the same bytes
therefore yields the same text, the same spans and the same SHA-256 content hash.

Metadata-only is a first-class result
-------------------------------------
A source may be readable but still not quotable — its rights are unreviewed, a robots directive
forbids a snippet, the main-content selector did not match, or the markup was too damaged to read.
In every such case the result is `ExtractionMode.METADATA_ONLY`: a title, publisher, locator,
licence and attribution are kept, `text` is `None`, `spans` is empty and `reason` names the honest
cause. An incomplete page never becomes a fabricated passage.

Refusals are typed and text-free
--------------------------------
`ExtractionError` carries one closed `ExtractionRefusal` kind and the D-06 code that kind maps to,
so a caller switches on a value rather than on an exception string. No refusal carries the locator,
a host, a redirect target, response headers or source text: the safe `message` names the rule and
`details` holds only D-06's allowlisted `field` and `limit` keys. The error text is therefore safe
to log and safe to render.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import ClassVar, Final, Protocol, runtime_checkable

from roleward.engine.contracts.base import content_hash_of
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.ids import is_instance_id
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceSpan,
    normalise_source_text,
)
from roleward.engine.ports.topic_research import PassageReuse
from roleward.engine.runtime.errors import ErrorDetails, ProviderFailure

#: Encoding of the extracted text and of the byte cap (Engine Spec section 3.2).
SOURCE_TEXT_ENCODING: Final[str] = "utf-8"

#: Ceiling for one fetched source, in bytes, as D-24 fixes it: 2 MiB per source.
MAX_SOURCE_BYTES: Final[int] = 2 * 1024 * 1024

#: Ceiling for one fetch, in seconds, as D-24 fixes it: 30 seconds per fetch.
MAX_FETCH_SECONDS: Final[float] = 30.0

#: Most redirect hops one fetch may follow. The chain is revalidated hop by hop, and a chain longer
#: than this is refused instead of being followed further.
MAX_REDIRECTS: Final[int] = 5

#: Most transient retries one fetch may make: D-24 allows exactly one.
MAX_TRANSIENT_RETRIES: Final[int] = 1

#: Most spans one extraction pins. A source with more paragraphs than this keeps its full text but
#: reports an incomplete span set, so no caller mistakes a bounded citation list for the whole page.
MAX_SPANS_PER_SOURCE: Final[int] = 512

#: Media types this extractor may parse. Anything else is a typed refusal, not a silent text guess.
ALLOWED_CONTENT_TYPES: Final[frozenset[str]] = frozenset(
    {"text/html", "application/xhtml+xml"}
)

#: Hosts every extractor must allow: the four providers D-23 names for the free search composite.
BASE_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset(
    {
        "learn.microsoft.com",
        "developer.mozilla.org",
        "en.wikipedia.org",
        "api.stackexchange.com",
    }
)

#: The one optional host, allowed only when the caller states the optional Brave key is configured.
OPTIONAL_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"api.search.brave.com"})

#: Record kind of a fetched public documentation page (LKRES section 3; API `kind` is a free
#: string).
SOURCE_KIND: Final[str] = "documentation"

#: Retrieval-index state of a freshly pinned span (LKRES section 3; the value is a free string).
SPAN_INDEX_STATE: Final[str] = "indexed"

#: Safe text a non-HTTPS refusal carries; it names the rule, never the submitted locator.
UNSUPPORTED_SCHEME_MESSAGE: Final[str] = (
    "only an https locator can be fetched, so a plain-http or other scheme is refused before any "
    "request is made"
)

#: Safe text a host outside the allowlist carries.
HOST_NOT_ALLOWED_MESSAGE: Final[str] = (
    "the locator names a host outside the approved public-source allowlist, so it is refused "
    "without a request"
)

#: Safe text an unsafe destination carries (Engine Spec T23).
UNSAFE_ADDRESS_MESSAGE: Final[str] = (
    "the locator resolves to a loopback, private, link-local, multicast or cloud-metadata address, "
    "so it is refused before a request is made"
)

#: Safe text a malformed locator or redirect target carries.
INVALID_LOCATOR_MESSAGE: Final[str] = (
    "the locator is not a well-formed https URL with a host and without embedded credentials, so "
    "it is refused"
)

#: Safe text a redirect chain over its hop bound carries.
REDIRECT_LIMIT_MESSAGE: Final[str] = (
    f"the redirect chain is longer than the {MAX_REDIRECTS}-hop limit, so it is refused"
)

#: Safe text an oversize response carries.
TOO_LARGE_MESSAGE: Final[str] = (
    f"the source is larger than the {MAX_SOURCE_BYTES}-byte limit, so it is refused instead of "
    "being truncated"
)

#: Safe text a fetch that reached its time cap carries.
TIMEOUT_MESSAGE: Final[str] = (
    f"the fetch exceeded the {MAX_FETCH_SECONDS:g}-second limit, so it is refused instead of "
    "returning a partial source"
)

#: Safe text an unexpected media type carries.
UNSUPPORTED_CONTENT_TYPE_MESSAGE: Final[str] = (
    "the source did not declare an HTML media type in the allowlist, so no text is extracted"
)

#: Safe text a non-success response carries.
HTTP_STATUS_MESSAGE: Final[str] = (
    "the source answered with a non-success status, so no text is extracted"
)

#: Safe text a transport failure after the one transient retry carries.
TRANSPORT_FAILURE_MESSAGE: Final[str] = (
    "the source could not be reached after the one permitted transient retry, so no text is "
    "extracted"
)

#: Safe text a response whose bytes cannot be decoded carries.
UNDECODABLE_MESSAGE: Final[str] = (
    "the source bytes are not valid in their declared charset, so no text is extracted"
)


class ExtractionMode(StrEnum):
    """How much of one source the extractor could pin (LKRES section 4 step 5; LK-03).

    Attributes:
        FULL: A per-host selector matched the main content and the source's rights permit an exact
            citation-only excerpt.
        HEURISTIC: The main content came from the generic fallback because no per-host selector is
            configured for the host. The text is still exact, but the boundary is inferred from the
            page rather than from knowledge of the publisher's markup.
        METADATA_ONLY: Only title, publisher, locator, licence and attribution are pinned. No text
            and no span exist, and `reason` says why (IDD section 4.3; LKRES section 4 step 7).
    """

    FULL = "full"
    HEURISTIC = "heuristic"
    METADATA_ONLY = "metadata_only"


class ExtractionReason(StrEnum):
    """Closed reason an extraction is heuristic or metadata-only.

    The vocabulary is closed so a caller can branch without parsing prose. Each member is a
    statement about this extraction, never a claim about the page's truth.

    Attributes:
        GENERIC_FALLBACK: The host has no per-host selector, so main content was guessed from a
            generic container. The extraction is heuristic.
        RIGHTS_METADATA_ONLY: The host rights are unreviewed or explicitly metadata-only, so no
            excerpt may be stored or shown.
        ROBOTS_NO_SNIPPET: The page or response asked for `noindex`, `noarchive` or `nosnippet`, so
            only metadata is kept.
        NO_MAIN_CONTENT: The selector did not match, or the matched container had no readable text,
            so no passage exists to cite.
        NO_TITLE: The page yielded no usable title, so the metadata cannot identify a citable
            version honestly.
        MALFORMED_HTML: The markup was too damaged or too deeply nested to read, so no passage is
            invented from it.
        SPAN_LIMIT: The source has more paragraphs than the span budget, so only the first
            `MAX_SPANS_PER_SOURCE` are pinned; the text is complete and the span set is explicitly
            incomplete.
    """

    GENERIC_FALLBACK = "generic_fallback"
    RIGHTS_METADATA_ONLY = "rights_metadata_only"
    ROBOTS_NO_SNIPPET = "robots_no_snippet"
    NO_MAIN_CONTENT = "no_main_content"
    NO_TITLE = "no_title"
    MALFORMED_HTML = "malformed_html"
    SPAN_LIMIT = "span_limit"

    @property
    def explanation(self) -> str:
        """Return the safe learner-facing explanation of this reason.

        Returns:
            One sentence naming what the extractor could not do. It quotes no page text and no
            locator, so it is safe to render or log.
        """
        return _REASON_EXPLANATIONS[self]


#: Safe explanation of each extraction reason, kept beside the closed vocabulary it describes.
_REASON_EXPLANATIONS: Final[Mapping[ExtractionReason, str]] = MappingProxyType(
    {
        ExtractionReason.GENERIC_FALLBACK: (
            "the publisher has no dedicated main-content selector, so the passage boundary is "
            "heuristic even though the extracted text is exact"
        ),
        ExtractionReason.RIGHTS_METADATA_ONLY: (
            "the source's reuse rights are unreviewed or metadata-only, so only its metadata is "
            "kept and no excerpt is shown"
        ),
        ExtractionReason.ROBOTS_NO_SNIPPET: (
            "the page asks not to be indexed, archived or excerpted, so only its metadata is kept"
        ),
        ExtractionReason.NO_MAIN_CONTENT: (
            "no main-content container matched or it held no readable text, so there is no passage "
            "to cite"
        ),
        ExtractionReason.NO_TITLE: (
            "the page yielded no usable title, so the extractor cannot identify a citable version "
            "honestly"
        ),
        ExtractionReason.MALFORMED_HTML: (
            "the markup was too damaged or too deeply nested to read, so no passage is invented "
            "from it"
        ),
        ExtractionReason.SPAN_LIMIT: (
            f"the source has more paragraphs than the {MAX_SPANS_PER_SOURCE}-span budget, so the "
            "text is complete but only the first spans are pinned"
        ),
    }
)


#: Reasons that may accompany a metadata-only result. A heuristic or span-limit reason belongs to a
#: readable extraction and is never a valid explanation for having no text at all.
_METADATA_ONLY_REASONS: Final[frozenset[ExtractionReason]] = frozenset(
    {
        ExtractionReason.RIGHTS_METADATA_ONLY,
        ExtractionReason.ROBOTS_NO_SNIPPET,
        ExtractionReason.NO_MAIN_CONTENT,
        ExtractionReason.NO_TITLE,
        ExtractionReason.MALFORMED_HTML,
    }
)


class ExtractionRefusal(StrEnum):
    """Closed set of reasons one locator yields no extractable source (plan section 7.6).

    Every member means "no source text; report the source as unavailable or limited". The detail is
    for the caller's explanation and for tests, never control flow that compares strings: the value
    is a `StrEnum` member and maps to one D-06 code below.

    Attributes:
        UNSUPPORTED_SCHEME: The locator is not `https`.
        HOST_NOT_ALLOWED: The locator's host is not on the exact allowlist.
        UNSAFE_ADDRESS: A resolved address is loopback, private, link-local, shared, multicast or a
            cloud metadata address.
        INVALID_LOCATOR: The locator or a redirect target is malformed, has no host or carries
            embedded credentials.
        REDIRECT_LIMIT: The redirect chain exceeds `MAX_REDIRECTS`.
        TOO_LARGE: The response exceeds `MAX_SOURCE_BYTES`; it is refused, never truncated.
        TIMEOUT: The fetch reached `MAX_FETCH_SECONDS`.
        UNSUPPORTED_CONTENT_TYPE: The response did not declare an allowed HTML media type.
        HTTP_STATUS: The source answered with a non-success status.
        TRANSPORT_FAILURE: The connection failed after the one permitted transient retry.
        UNDECODABLE: The response bytes are not valid in their declared charset.
    """

    UNSUPPORTED_SCHEME = "unsupported_scheme"
    HOST_NOT_ALLOWED = "host_not_allowed"
    UNSAFE_ADDRESS = "unsafe_address"
    INVALID_LOCATOR = "invalid_locator"
    REDIRECT_LIMIT = "redirect_limit"
    TOO_LARGE = "too_large"
    TIMEOUT = "timeout"
    UNSUPPORTED_CONTENT_TYPE = "unsupported_content_type"
    HTTP_STATUS = "http_status"
    TRANSPORT_FAILURE = "transport_failure"
    UNDECODABLE = "undecodable"


#: D-06 code each refusal reports, so the API and the research runtime need no second vocabulary.
#:
#: A refused scheme, host or destination is a policy outcome; an unusable locator, an oversize or
#: wrongly typed document and undecodable bytes fail the document contract; an unreachable or slow
#: source is unavailable.
REFUSAL_CODES: Final[Mapping[ExtractionRefusal, ErrorCode]] = MappingProxyType(
    {
        ExtractionRefusal.UNSUPPORTED_SCHEME: ErrorCode.POLICY_REJECTED,
        ExtractionRefusal.HOST_NOT_ALLOWED: ErrorCode.POLICY_REJECTED,
        ExtractionRefusal.UNSAFE_ADDRESS: ErrorCode.POLICY_REJECTED,
        ExtractionRefusal.INVALID_LOCATOR: ErrorCode.POLICY_REJECTED,
        ExtractionRefusal.REDIRECT_LIMIT: ErrorCode.POLICY_REJECTED,
        ExtractionRefusal.TOO_LARGE: ErrorCode.INVALID_DOCUMENT,
        ExtractionRefusal.TIMEOUT: ErrorCode.SOURCE_UNAVAILABLE,
        ExtractionRefusal.UNSUPPORTED_CONTENT_TYPE: ErrorCode.INVALID_DOCUMENT,
        ExtractionRefusal.HTTP_STATUS: ErrorCode.SOURCE_UNAVAILABLE,
        ExtractionRefusal.TRANSPORT_FAILURE: ErrorCode.SOURCE_UNAVAILABLE,
        ExtractionRefusal.UNDECODABLE: ErrorCode.INVALID_DOCUMENT,
    }
)


class ExtractionError(ProviderFailure):
    """A locator yielded no usable source, with a closed reason and the D-06 code it maps to.

    The class is the seam's single catch point: `except ExtractionError` is everything a research
    handler needs to keep the source unavailable and the pack `limited`, and `kind` explains the
    refusal without parsing a message.

    Attributes:
        kind: Closed reason no source text was produced.
        code: D-06 code `REFUSAL_CODES` maps the kind to.
        message: Safe summary naming the rule; it never quotes a locator, host, redirect target,
            response header or source text.
        details: Allowlisted D-06 facts only: `field` for the rule and `limit` for a ceiling.
        retryable: Always False. The adapter already made the one permitted transient retry, and a
            refused scheme, host, address, size, time or document cannot be fixed by repeating the
            identical request.
    """

    kind: ExtractionRefusal

    detail_keys: ClassVar[frozenset[str]] = frozenset({"field", "limit"})

    def __init__(
        self,
        kind: ExtractionRefusal,
        message: str,
        *,
        details: ErrorDetails | None = None,
    ) -> None:
        """Build one refusal from its closed kind, safe text and allowlisted details.

        Args:
            kind: Which of the closed refusal reasons happened.
            message: Safe summary text; it must not quote a locator, host or source content.
            details: Optional `field` and `limit` facts only.

        Raises:
            ValueError: If `message` is empty or a detail key or value is outside this class's
                allowlist, both of which are programmer errors at the raising site.
        """
        super().__init__(REFUSAL_CODES[kind], message, details=details, retryable=False)
        self.kind = kind


@dataclass(frozen=True, slots=True)
class ExtractionRequest:
    """One approved locator and the snapshot identity the application is asking to pin.

    The application mints the snapshot identifier and chooses the version and applicability; this
    request is the handoff between identity and extraction, not a way for an adapter to create a
    record. `version` and `applicability` become `SourceSnapshot` fields, so a version-sensitive
    source cannot be cited silently as version-independent (LKRES section 3).

    Attributes:
        locator: Public https locator to fetch. It is untrusted input: it selects a source and never
            grants access to one.
        snapshot_id: Application-issued `source:<uuid7>` identifier of the snapshot this extraction
            will describe.
        applicability: What the source applies to, for example a target technology version or
            `version-independent`. Required and non-empty.
        version: Monotonic version of the source this extraction captures; at least one.
    """

    locator: str
    snapshot_id: str
    applicability: str
    version: int = 1

    def __post_init__(self) -> None:
        """Prove the request can describe a storable snapshot before a fetch is attempted.

        Raises:
            ValueError: If the locator is blank, the snapshot identifier is not a `source:<uuid7>`
                value, the applicability is blank, or the version is not a positive integer. Each
                case is a programmer error in the caller, not a learner-facing outcome.
        """
        if not self.locator.strip():
            raise ValueError("an extraction request needs a non-empty locator")
        if not is_instance_id(self.snapshot_id):
            raise ValueError("an extraction request needs a source:<uuid7> snapshot identifier")
        if not self.snapshot_id.startswith("source:"):
            raise ValueError("an extraction snapshot identifier uses the source: prefix")
        if not self.applicability.strip():
            raise ValueError("an extraction request needs a non-empty applicability statement")
        # `bool` is an `int` subclass; a boolean version would compare as 1 or 0 by accident.
        if type(self.version) is not int or self.version < 1:
            raise ValueError("an extraction version is a positive integer")


@dataclass(frozen=True, slots=True)
class ExtractedSource:
    """One pinned public source: metadata, exact citation text and exact spans, or metadata only.

    The value is what the research runtime saves. Its snapshot is a contract `SourceSnapshot`, its
    `text` is the normalised text the spans address, and each `SourceSpan` excerpt is exactly the
    slice it names. For a metadata-only source the text and spans are absent and `reason` says why,
    so no caller can render a blank quote as if it were source text (LK-03).

    Attributes:
        snapshot: Immutable snapshot metadata: identifier, version, title, publisher, canonical
            locator, access state, reuse policy, extraction status, content hash, retrieval date,
            applicability and visibility.
        text: Exact normalised extracted text, or `None` for a metadata-only source. When present
            it is the offset space of every span and the bytes the snapshot hash describes.
        spans: Pinned citation spans in text order, non-overlapping, each naming `snapshot.id` and
            quoting exactly `text[start:end]`. Empty exactly for metadata-only.
        reuse: What the source permits, from the topic-acquisition vocabulary. It is
            `CITATION_ONLY` for the approved public hosts and `METADATA_ONLY` for a metadata-only
            result; nothing here upgrades a source to redistribution.
        licence: Human-readable licence statement stored beside the snapshot. Non-empty even when
            the licence is unknown, in which case it says so.
        attribution: Human-readable attribution the learner can be shown with the citation.
        mode: Whether the extraction is full, heuristic or metadata-only.
        reason: Closed reason the extraction is heuristic or metadata-only, or `None` for a full
            extraction with complete spans.
        spans_complete: True when every paragraph of the text is covered by a span. False only when
            the source exceeded `MAX_SPANS_PER_SOURCE`; the text remains complete and `reason` is
            `SPAN_LIMIT`.
    """

    snapshot: SourceSnapshot
    text: str | None
    spans: tuple[SourceSpan, ...]
    reuse: PassageReuse
    licence: str
    attribution: str
    mode: ExtractionMode
    reason: ExtractionReason | None = None
    spans_complete: bool = True

    def __post_init__(self) -> None:
        """Re-prove the citation invariant and the metadata-only boundary.

        Raises:
            ValueError: If a field is not its declared type, a licence or attribution is blank, a
                metadata-only source carries text or spans, a readable source has no text or span,
                a span names another snapshot, spans are unordered or overlapping, an excerpt is
                not exactly `text[start:end]`, the content hash does not describe the text, or the
                mode, reason and span completeness disagree. Each case is a programmer error in an
                adapter that built the value, not a learner-facing outcome.
        """
        if type(self.snapshot) is not SourceSnapshot:
            raise ValueError("an extracted source carries one SourceSnapshot")
        if type(self.reuse) is not PassageReuse:
            raise ValueError("an extracted source names one PassageReuse")
        if type(self.mode) is not ExtractionMode:
            raise ValueError("an extracted source names one ExtractionMode")
        if self.reason is not None and type(self.reason) is not ExtractionReason:
            raise ValueError("an extracted source reason is an ExtractionReason or None")
        if type(self.spans_complete) is not bool:
            raise ValueError("an extracted source reports span completeness as a boolean")
        for name in ("licence", "attribution"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"an extracted source needs a non-empty {name}")
        if self.mode is ExtractionMode.METADATA_ONLY:
            self._require_metadata_only()
            return
        self._require_citable_text()

    def _require_metadata_only(self) -> None:
        """Prove a metadata-only result carries no text, no span and an honest reason.

        Raises:
            ValueError: If text or a span exists, the snapshot or reuse policy is not metadata-only,
                no reason is stated, or the result claims a complete span set it does not have.
        """
        if self.text is not None:
            raise ValueError(
                "a metadata-only source carries no text, because no excerpt may be stored or shown"
            )
        if self.spans:
            raise ValueError("a metadata-only source carries no spans and no invented excerpt")
        if self.snapshot.reuse_policy is not SourceReusePolicy.METADATA_ONLY:
            raise ValueError("a metadata-only source records the metadata-only reuse policy")
        if self.reuse is not PassageReuse.METADATA_ONLY:
            raise ValueError("a metadata-only source records the metadata-only passage reuse")
        if self.reason is None:
            raise ValueError("a metadata-only source states why it has no excerpt")
        if self.reason not in _METADATA_ONLY_REASONS:
            raise ValueError("a metadata-only source states a metadata-only reason")
        if not self.spans_complete:
            raise ValueError("a metadata-only source has no spans, so its span set is complete")

    def _require_citable_text(self) -> None:
        """Prove a readable extraction has exact text, exact spans and matching provenance.

        Raises:
            ValueError: If the snapshot is unavailable or metadata-only, the reuse forbids an
                excerpt, the text is missing or not normalised, the content hash or a span does not
                describe it, the spans are unordered or overlapping, or the reason and span
                completeness contradict the mode.
        """
        if self.snapshot.access_state is not SourceAccessState.AVAILABLE:
            raise ValueError("a readable extraction records an available source")
        if self.snapshot.reuse_policy is not SourceReusePolicy.PERMITTED:
            raise ValueError("a readable extraction records the permitted reuse policy")
        if not self.reuse.allows_excerpt:
            raise ValueError("a readable extraction needs a reuse that permits an excerpt")
        if self.text is None or not self.text:
            raise ValueError("a readable extraction carries its exact non-empty text")
        if normalise_source_text(self.text) != self.text:
            raise ValueError("extracted text is already normalised to LF line endings")
        if content_hash_of(self.text) != self.snapshot.content_hash:
            raise ValueError("the snapshot content hash describes the exact extracted text")
        if not self.spans:
            raise ValueError("a readable extraction pins at least one exact citation span")
        previous_end = 0
        for span in self.spans:
            if type(span) is not SourceSpan:
                raise ValueError("an extracted span is a SourceSpan")
            if span.snapshot_id != self.snapshot.id:
                raise ValueError("every extracted span names the extracted snapshot")
            if span.start < previous_end:
                raise ValueError("extracted spans are ordered and non-overlapping")
            # `verify_excerpt` is the contract's own proof that the excerpt is the exact slice.
            span.verify_excerpt(self.text)
            previous_end = span.end
        self._require_mode_and_reason()

    def _require_mode_and_reason(self) -> None:
        """Prove the mode, reason and span completeness tell one consistent story.

        Raises:
            ValueError: If a full extraction carries a heuristic reason, a heuristic extraction
                gives no reason, a span limit is claimed with a complete span set, or an incomplete
                span set has any other reason.
        """
        if self.reason is ExtractionReason.SPAN_LIMIT and self.spans_complete:
            raise ValueError("a span limit is reported only when the span set is incomplete")
        if not self.spans_complete and self.reason is not ExtractionReason.SPAN_LIMIT:
            raise ValueError("an incomplete span set states the span-limit reason")
        if self.mode is ExtractionMode.FULL and self.reason not in (
            None,
            ExtractionReason.SPAN_LIMIT,
        ):
            raise ValueError("a full extraction carries no heuristic or metadata-only reason")
        if self.mode is ExtractionMode.HEURISTIC and self.reason not in (
            ExtractionReason.GENERIC_FALLBACK,
            ExtractionReason.SPAN_LIMIT,
        ):
            raise ValueError("a heuristic extraction states the generic-fallback reason")
        if (
            self.reason is ExtractionReason.GENERIC_FALLBACK
            and self.mode is not ExtractionMode.HEURISTIC
        ):
            raise ValueError("the generic-fallback reason belongs to a heuristic extraction")

    @property
    def source_id(self) -> str:
        """Return the snapshot identifier this extraction describes.

        Returns:
            The application-issued `source:<uuid7>` value the request supplied.
        """
        return self.snapshot.id

    @property
    def title(self) -> str:
        """Return the human-readable source title (LKRES section 3).

        Returns:
            The title stored on the snapshot.
        """
        return self.snapshot.title

    @property
    def publisher(self) -> str | None:
        """Return the publisher or site name when the extractor knows one.

        Returns:
            The snapshot's publisher, or `None` when no publisher was recorded.
        """
        return self.snapshot.publisher

    @property
    def locator(self) -> str:
        """Return the canonical locator the source was read from.

        Returns:
            The final hop's canonical https URL, with no fragment.
        """
        return self.snapshot.locator

    @property
    def content_hash(self) -> str:
        """Return the SHA-256 the snapshot stores for its exact text or raw bytes.

        Returns:
            The lowercase digest. For a readable source it describes `text`; for a metadata-only
            source it describes the fetched bytes, because no text is stored.
        """
        return self.snapshot.content_hash

    @property
    def is_metadata_only(self) -> bool:
        """Report whether this extraction keeps metadata and no excerpt.

        Returns:
            True exactly for `ExtractionMode.METADATA_ONLY`.
        """
        return self.mode is ExtractionMode.METADATA_ONLY

    @property
    def is_heuristic(self) -> bool:
        """Report whether the main-content boundary was inferred by the generic fallback.

        Returns:
            True exactly for `ExtractionMode.HEURISTIC`.
        """
        return self.mode is ExtractionMode.HEURISTIC

    @property
    def excerpts(self) -> tuple[str, ...]:
        """Return every exact quote the learner may be shown, in text order.

        Returns:
            The span excerpts for a readable source, and an empty tuple for a metadata-only source.
            An empty tuple is the explicit "no excerpt" result LK-03 requires.
        """
        return tuple(span.excerpt for span in self.spans)


def raw_content_hash(content: bytes) -> str:
    """Hash fetched bytes for a metadata-only snapshot that stores no text.

    Args:
        content: Response body exactly as the transport delivered it.

    Returns:
        The lowercase SHA-256 hex digest. Hashing bytes rather than decoded text keeps the value
        available for a source whose text may not be stored, and makes two extractions of the same
        response agree.
    """
    return hashlib.sha256(content).hexdigest()


@runtime_checkable
class ContentExtractor(Protocol):
    """What the engine requires from any safe public-content extraction backend.

    Implementations live behind this protocol so the bounded HTTP adapter and a future replacement
    stay interchangeable. An implementation fetches one approved locator at a time, applies the
    safety rules in this module, and returns either a pinned source or `ExtractionError`. It writes
    nothing, keeps no state between calls, and treats every page byte as untrusted data (ADR-004
    D-06; Engine Spec section 10): nothing inside a page may widen permissions or become an
    instruction.
    """

    def extract(self, request: ExtractionRequest, /) -> ExtractedSource:
        """Fetch one approved locator and return its pinned metadata and exact spans.

        Args:
            request: Approved locator plus the application-issued snapshot identity, version and
                applicability.

        Returns:
            The pinned source. A readable source carries exact text and spans; a source whose
            extraction or rights are uncertain is metadata-only with no text and no excerpt.

        Raises:
            ExtractionError: When no source can be pinned. `kind` is one of `ExtractionRefusal`;
                the caller keeps the source unavailable and never substitutes invented material.
        """
        ...
