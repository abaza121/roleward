"""The transport-free private PDF preview seam the engine depends on.

Engine Spec section 4.2 lets `ingest_source` accept an authorised file, text or URL, and PRD US-03 /
S2-02 require a private PDF upload with a safe preview. Plan section 5 "Input formats and safety"
chose option B for I1: paste first, then a private PDF scan and preview for synthetic fixtures
behind a replaceable parser and a fail-closed scanner, with the approved CP7 ceilings of 128 KiB of
text, 10,000,000 PDF bytes, 20 pages and five seconds of parsing. This module is that contract. The
local fixture adapter is `roleward.adapters.pdf_preview`; operational scanning stays with
S2-02/S6-04.

Scanning vocabulary and the adapters behind it
----------------------------------------------
`PdfScanner` is the one scanner protocol and `ScanVerdict` the one verdict vocabulary: there is no
second "document scanner" contract, and `DocumentScanner` is an alias for the same protocol for
callers that spell it the other way. Two adapters implement it today, both in
`roleward.adapters.pdf_preview`: `FixturePdfScanner`, which approves only registered synthetic
content digests, and `UnconfiguredDocumentScanner`, which answers `UNAVAILABLE` for every payload
because no operational scanner is configured in this milestone. An operational scanner is a new
class behind this same protocol and is CP15/S2-02 work, not this milestone's; until one exists an
unconfigured deployment refuses every document rather than previewing it unscanned.

The gate order is the contract
------------------------------
One function per gate lives here, so the order is stated once and an adapter cannot quietly reorder
it. In order, before any parser sees the bytes:

1. `require_declared_pdf` — the declared media type is exactly `application/pdf`.
2. `require_pdf_signature` — the bytes begin with `%PDF-`.
3. `require_pdf_size` — at most `MAX_PDF_BYTES`; oversize input is refused, never truncated.
4. `require_scan_verdict` — only `clean` is accepted. `malicious`, `unknown` and `unavailable` are
   refusals, so "no verdict" can never be read as clean; a value that is not a `ScanVerdict` member
   is refused too, because failing closed is the only safe reading of an unexpected answer.
5. A `PdfParser` reads the bytes, refusing encrypted documents, active content and malformed
   structure instead of decrypting or ignoring either.
6. `require_page_bound` and `require_parse_seconds` bound the parser's work, and
   `build_previewed_document` bounds the extracted text.

Independence
------------
The port imports only the standard library, `roleward.engine.contracts` and the engine's own
runtime helpers. It knows nothing about storage, scope, a web framework, a model, a network client,
an OCR engine or an external binary, so a preview can never reach one by accident. The scanner and
parser are separate protocols: a verdict problem and a parse problem are different failure domains,
and the adapter supplies both behind these seams.

What a preview is, and is not
-----------------------------
A `PreviewedDocument` is preview data. It is not a saved `SourceSnapshot`: I1.17/I1.19 save the
confirmed text through the normal ingest path, mint the source identity there, and can therefore
apply authorisation, idempotency and retention. Nothing in this module has an owner, journey or
identifier, and nothing here writes a record, an event or a ledger entry. A refusal consequently
leaves no evidence behind — it is one typed exception the caller turns into paste fallback.

Refusals and paste fallback
---------------------------
`PdfPreviewError` carries one closed `PreviewRefusal` kind and the D-06 code that kind maps to, so a
caller switches on a value rather than on an exception string. Every kind means "no preview; offer
edited text or paste fallback" (PRD US-02 AC2, US-03). No refusal carries PDF bytes, a file path,
page text or a scanner's vendor detail: the safe `message` names the rule and `details` holds only
`field` and `limit`, because `PdfPreviewError.detail_keys` narrows D-06's allowlist to those two.

Parsing limits are not a promise about wall time
------------------------------------------------
`require_parse_seconds` is checked before the first page and after every page, so a document cannot
exceed `MAX_PARSE_SECONDS` across the extraction loop. A single pathological page can still take
longer inside the library before the next check runs; the parser's own resource limits and the
20-page ceiling bound that window. Operational isolation of a parser process is an S2/S6 concern and
is not claimed here.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import ClassVar, Final, Protocol, runtime_checkable

from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.sources import normalise_source_text
from roleward.engine.runtime.errors import ErrorDetails, ProviderFailure
from roleward.engine.runtime.input_text import MAX_INPUT_TEXT_BYTES

#: The one declared media type a preview accepts (plan section 5, option B; I1.02).
PDF_MEDIA_TYPE: Final[str] = "application/pdf"

#: Bytes every PDF file begins with, per ISO 32000-1 section 7.5.2.
PDF_SIGNATURE: Final[bytes] = b"%PDF-"

#: Ceiling for one uploaded PDF, in bytes, as approved at CP7. It is checked before scanning or
#: parsing and is never applied by truncation.
MAX_PDF_BYTES: Final[int] = 10_000_000

#: Ceiling for the pages the parser may extract text from, as approved at CP7.
MAX_PDF_PAGES: Final[int] = 20

#: Ceiling for parsing wall time, in seconds, as approved at CP7.
MAX_PARSE_SECONDS: Final[float] = 5.0

#: Encoding of the preview text, fixed by the stored-text contract (Engine Spec section 3.2).
PREVIEW_TEXT_ENCODING: Final[str] = "utf-8"

#: Ceiling for the preview text, in UTF-8 bytes.
#:
#: It equals I1.02's `MAX_INPUT_TEXT_BYTES`, because the confirmed preview text is saved through
#: that ingest path: refusing oversize extraction here means the learner falls back immediately
#: instead of editing a preview that could never be saved. A test pins the two constants together.
MAX_PREVIEW_TEXT_BYTES: Final[int] = MAX_INPUT_TEXT_BYTES

#: Safe text a media-type refusal carries; it names the rule, never the submitted value.
WRONG_MEDIA_TYPE_MESSAGE: Final[str] = (
    "only a file declared as application/pdf can be previewed; paste the text instead"
)

#: Safe text a signature refusal carries.
BAD_SIGNATURE_MESSAGE: Final[str] = (
    "the file does not begin with a PDF signature, so it is not a PDF; paste the text instead"
)

#: Safe text an oversize upload refusal carries.
OVERSIZE_FILE_MESSAGE: Final[str] = (
    f"the file is larger than the {MAX_PDF_BYTES}-byte PDF limit; shrink it or paste the text "
    "instead"
)

#: Safe text a document with too many pages carries.
OVERSIZE_PAGE_MESSAGE: Final[str] = (
    f"the PDF has more than {MAX_PDF_PAGES} pages, the most a preview will read; paste the text "
    "instead"
)

#: Safe text an oversize extraction refusal carries.
OVERSIZE_TEXT_MESSAGE: Final[str] = (
    f"the PDF's text is larger than the {MAX_PREVIEW_TEXT_BYTES}-byte private-text limit; paste "
    "the text instead"
)

#: Safe text a malicious scan verdict carries; it names no scanner, no signature and no file.
MALICIOUS_SCAN_MESSAGE: Final[str] = (
    "the upload scan rejected this file; it will not be previewed, so paste the text instead"
)

#: Safe text an unknown, unavailable or unusable scan verdict carries.
SCAN_UNAVAILABLE_MESSAGE: Final[str] = (
    "the file could not be scanned with a clean verdict, so it is refused; retry later or paste "
    "the text instead"
)

#: Safe text a parse that outlives the time bound carries.
PARSE_TIMEOUT_MESSAGE: Final[str] = (
    f"the PDF took longer than {MAX_PARSE_SECONDS:g} seconds to parse; paste the text instead"
)

#: Safe text an active-content refusal carries.
ACTIVE_CONTENT_MESSAGE: Final[str] = (
    "the PDF carries active content — actions, JavaScript, a form, an embedded file or media — "
    "so it will not be previewed; paste the text instead"
)

#: Safe text an encrypted-document refusal carries.
ENCRYPTED_MESSAGE: Final[str] = (
    "the PDF is encrypted, so it is refused rather than decrypted; paste the text instead"
)

#: Safe text a malformed-document refusal carries.
MALFORMED_MESSAGE: Final[str] = "the PDF could not be read and is refused; paste the text instead"

#: Safe text an extraction that yields no text carries.
IMAGE_ONLY_MESSAGE: Final[str] = (
    "the PDF carries no extractable text, as a scanned or image-only document does, so it cannot "
    "be previewed; paste the text instead"
)


class ScanVerdict(StrEnum):
    """What an upload scanner reports about one file (plan section 5, option B).

    The four members are the whole vocabulary a preview accepts, and only `CLEAN` permits parsing.
    `UNKNOWN` exists so a scanner that cannot classify a file has something other than "clean" to
    say; `UNAVAILABLE` exists so an outage is distinguishable from a verdict while still failing
    closed. Neither is an error the caller can catch: both arrive as the one
    `SCAN_UNAVAILABLE` refusal, because the learner's next step is the same.

    Attributes:
        CLEAN: The file may be parsed. In I1 only an explicitly registered synthetic fixture can
            reach this verdict, because no operational scanner exists in this milestone.
        MALICIOUS: The scanner found a malicious document, so the file is refused.
        UNKNOWN: The scanner ran but returned no usable verdict, so the file is refused.
        UNAVAILABLE: No verdict was obtained — the scanner was missing, unreachable or failed —
            so the file is refused.
    """

    CLEAN = "clean"
    MALICIOUS = "malicious"
    UNKNOWN = "unknown"
    UNAVAILABLE = "unavailable"


class PreviewRefusal(StrEnum):
    """Closed set of reasons one private PDF yields no preview (plan section 5, option B).

    Every member means "no preview; offer edited text or paste fallback", so a caller may fall back
    for all of them and use the member only to explain why. The vocabulary is closed because it
    reaches the D-06 code mapping and error details, where free-form text from a parser or a
    scanner must never appear.

    Attributes:
        OVERSIZE: The upload, its page count or its extracted text exceeded an approved ceiling.
            `details["field"]` is `content`, `pages` or `text` for the three cases.
        WRONG_MEDIA_TYPE: The declared media type was not `application/pdf`.
        BAD_SIGNATURE: The bytes did not begin with the PDF signature.
        MALICIOUS: The scanner returned a malicious verdict.
        SCAN_UNAVAILABLE: The scanner returned an unknown or unavailable verdict, no verdict at
            all, or something that is not a `ScanVerdict` member.
        TIMEOUT: Parsing exceeded `MAX_PARSE_SECONDS`.
        ACTIVE_CONTENT: The document carries active content: actions, JavaScript, a form, an
            embedded file or media.
        ENCRYPTED: The document is encrypted, so it is refused instead of decrypted.
        MALFORMED: The local parser could not read the document, or its text cannot be stored.
        IMAGE_ONLY: Extraction produced no text at all, as a scanned or image-only document does.
    """

    OVERSIZE = "oversize"
    WRONG_MEDIA_TYPE = "wrong_media_type"
    BAD_SIGNATURE = "bad_signature"
    MALICIOUS = "malicious"
    SCAN_UNAVAILABLE = "scan_unavailable"
    TIMEOUT = "timeout"
    ACTIVE_CONTENT = "active_content"
    ENCRYPTED = "encrypted"
    MALFORMED = "malformed"
    IMAGE_ONLY = "image_only"


#: D-06 code each refusal reports, so the HTTP layer maps a preview failure without a second
#: vocabulary. A document that does not meet the upload contract is `INVALID_DOCUMENT`; a file the
#: policy refuses — a malicious verdict or active content — is `POLICY_REJECTED`; a scan or parse
#: that could not complete in time is the transient `SOURCE_UNAVAILABLE`.
REFUSAL_CODES: Final[Mapping[PreviewRefusal, ErrorCode]] = MappingProxyType(
    {
        PreviewRefusal.OVERSIZE: ErrorCode.INVALID_DOCUMENT,
        PreviewRefusal.WRONG_MEDIA_TYPE: ErrorCode.INVALID_DOCUMENT,
        PreviewRefusal.BAD_SIGNATURE: ErrorCode.INVALID_DOCUMENT,
        PreviewRefusal.MALICIOUS: ErrorCode.POLICY_REJECTED,
        PreviewRefusal.SCAN_UNAVAILABLE: ErrorCode.SOURCE_UNAVAILABLE,
        PreviewRefusal.TIMEOUT: ErrorCode.SOURCE_UNAVAILABLE,
        PreviewRefusal.ACTIVE_CONTENT: ErrorCode.POLICY_REJECTED,
        PreviewRefusal.ENCRYPTED: ErrorCode.INVALID_DOCUMENT,
        PreviewRefusal.MALFORMED: ErrorCode.INVALID_DOCUMENT,
        PreviewRefusal.IMAGE_ONLY: ErrorCode.INVALID_DOCUMENT,
    }
)

#: Refusals where retrying the same upload unchanged may succeed.
#:
#: Only the two infrastructural outcomes are here: a scanner that was unavailable and a parse that
#: overran in a loaded moment. Every deterministic refusal — a wrong type, a bad signature, an
#: oversize document, active content, an encrypted or malformed file, an image-only page — produces
#: the same answer on a retry, so sending the learner round a loop would waste their time.
RETRYABLE_REFUSALS: Final[frozenset[PreviewRefusal]] = frozenset(
    {PreviewRefusal.SCAN_UNAVAILABLE, PreviewRefusal.TIMEOUT}
)


class PdfPreviewError(ProviderFailure):
    """A private PDF yielded no preview, with a closed reason and the D-06 code it maps to.

    The class is the seam's single catch point: `except PdfPreviewError` is everything an upload
    handler needs to offer edited text or paste fallback, and `kind` explains the refusal without
    parsing a message. Membership of the `ProviderFailure` family follows the source-acquisition
    seam: the surroundings could not supply usable source text. The authoritative discriminator is
    `code`; `retryable` is derived from the kind through `RETRYABLE_REFUSALS`, so a raising site
    cannot claim a deterministic refusal is worth retrying.

    Attributes:
        kind: Closed reason no preview was produced.
        code: D-06 code `REFUSAL_CODES` maps the kind to, so the API needs no second vocabulary.
        message: Safe summary naming the rule that refused; it never quotes the file's bytes, its
            path, its page text or a scanner's vendor detail.
        details: Allowlisted facts only: `field` naming the gate and `limit` naming a ceiling.
        retryable: True only for `SCAN_UNAVAILABLE` and `TIMEOUT`; see `RETRYABLE_REFUSALS`.
    """

    kind: PreviewRefusal

    detail_keys: ClassVar[frozenset[str]] = frozenset({"field", "limit"})

    def __init__(
        self,
        kind: PreviewRefusal,
        message: str,
        *,
        details: ErrorDetails | None = None,
    ) -> None:
        """Build one refusal from its closed kind, safe text and allowlisted details.

        Args:
            kind: Which of the closed refusal reasons happened.
            message: Safe summary text; it must not quote the upload, its text or a scanner.
            details: Optional `field` and `limit` facts only.

        Raises:
            ValueError: If `message` is empty or a detail key or value is outside this class's
                allowlist, both of which are programmer errors at the raising site.
        """
        super().__init__(
            REFUSAL_CODES[kind],
            message,
            details=details,
            retryable=kind in RETRYABLE_REFUSALS,
        )
        self.kind = kind


@dataclass(frozen=True, slots=True)
class PageLocator:
    """One page's slice of the preview text, so a citation can name the page it came from.

    Offsets are zero-based Unicode code-point indices with an exclusive end into
    `PreviewedDocument.text`, the same convention Engine Spec section 3.2 fixes for source spans.
    They are produced only by `build_previewed_document`, which proves the slice is the page's own
    normalised text, so a locator can be turned into a span without re-checking the arithmetic.

    Attributes:
        page_number: One-based page number in the document, as a reader shows it.
        start: Code-point offset of the page's first extracted character.
        end: Exclusive code-point offset after the page's last extracted character; strictly greater
            than `start`, because a page with no text contributes no locator.
    """

    page_number: int
    start: int
    end: int

    def __post_init__(self) -> None:
        """Prove the locator is a non-empty, ordered slice of a page.

        Raises:
            ValueError: If the page number is not positive or the range is not a non-empty,
                non-negative interval. Each case is a programmer error, not a learner outcome.
        """
        if self.page_number < 1:
            raise ValueError("a page locator needs a one-based page number")
        if self.start < 0 or self.end <= self.start:
            raise ValueError("a page locator needs 0 <= start < end")


@dataclass(frozen=True, slots=True)
class ParsedPdf:
    """What one parser read: the text of every page, in order, and who read it.

    The tuple has one entry per page — an empty string for a page with no extractable text — so the
    page count is its length and no page number can drift. The text is exactly as the parser decoded
    it; `build_previewed_document` normalises line endings once, after the page ceiling has been
    applied.

    Attributes:
        page_texts: Extracted text in page order, one entry per page.
        parser: Parser identity the result reports, for example `pypdf 7.2.0`. It is a version
            record, never a path or a configuration dump.
    """

    page_texts: tuple[str, ...]
    parser: str

    def __post_init__(self) -> None:
        """Prove the parser named itself, so a result can say what read the document.

        Raises:
            ValueError: If `parser` is blank, which is a programmer error in the parser rather than
                a learner outcome.
        """
        if not self.parser.strip():
            raise ValueError("a parsed document needs a non-empty parser identity")


@dataclass(frozen=True, slots=True)
class PreviewedDocument:
    """Editable preview text with page locators, the page count and the parser identity.

    The value is deliberately not a snapshot. I1.17/I1.19 save `text` after the learner confirms it,
    and that save is where identity, scope, hashing and retention apply (ADR-004). Construction
    re-proves every invariant `build_previewed_document` establishes, so a caller can trust the
    offsets without re-deriving them.

    Attributes:
        text: The preview text: the extracted page texts, line endings normalised once, joined with
            one LF per page boundary. It is non-empty, already in the offset space and within
            `MAX_PREVIEW_TEXT_BYTES` of UTF-8.
        pages: One locator per page that carried text, in page order. Joined with an LF, its slices
            are exactly `text`; a page with no extracted text has no locator.
        page_count: Number of pages the parser reported, including pages without text, so a partly
            scanned document is visible rather than silently shortened.
        parser: Parser identity, for example `pypdf 7.2.0`.
        byte_count: Size of `text` as UTF-8 bytes, the count a later save hashes and bounds.
    """

    text: str
    pages: tuple[PageLocator, ...]
    page_count: int
    parser: str
    byte_count: int

    def __post_init__(self) -> None:
        """Prove the preview is a consistent, storable offset space.

        Raises:
            ValueError: If the text is empty, still carries a carriage return, has no UTF-8
                encoding or exceeds the text ceiling; if the page count or parser identity is
                outside its documented range; or if a locator leaves the text, names a page the
                document does not have, is out of order, or does not reconstruct `text` when the
                slices are joined. Each case is a programmer error in the builder, not a
                learner-facing outcome, so it is not a refusal.
        """
        if not self.text:
            raise ValueError("a preview needs non-empty text; refuse image-only input instead")
        if normalise_source_text(self.text) != self.text:
            raise ValueError(
                "preview text must already carry LF line endings; normalise it once before "
                "building the preview so offsets cannot drift"
            )
        try:
            encoded = self.text.encode(PREVIEW_TEXT_ENCODING)
        except UnicodeEncodeError as error:
            raise ValueError(
                "preview text carries a lone surrogate and has no UTF-8 encoding"
            ) from error
        if self.byte_count != len(encoded):
            raise ValueError(
                f"byte_count {self.byte_count} disagrees with the {len(encoded)} bytes of the "
                "preview text"
            )
        if len(encoded) > MAX_PREVIEW_TEXT_BYTES:
            raise ValueError(
                f"preview text is {len(encoded)} bytes of UTF-8 but the ceiling is "
                f"{MAX_PREVIEW_TEXT_BYTES}; refuse it instead of truncating it"
            )
        if not 1 <= self.page_count <= MAX_PDF_PAGES:
            raise ValueError(
                f"page_count {self.page_count} is outside the 1..{MAX_PDF_PAGES} a preview reads"
            )
        if not self.parser.strip():
            raise ValueError("a preview needs a non-empty parser identity")
        if not self.pages:
            raise ValueError("a preview needs at least one page locator")
        previous_page = 0
        for locator in self.pages:
            if locator.page_number <= previous_page:
                raise ValueError("page locators must follow page order without repeats")
            if locator.page_number > self.page_count:
                raise ValueError("a page locator names a page the document does not have")
            if locator.end > len(self.text):
                raise ValueError("a page locator addresses text the preview does not contain")
            previous_page = locator.page_number
        reconstructed = "\n".join(self.text[locator.start : locator.end] for locator in self.pages)
        if reconstructed != self.text:
            raise ValueError(
                "the page locators do not reconstruct the preview text; join their slices with an "
                "LF and compare"
            )


@runtime_checkable
class PdfScanner(Protocol):
    """What the engine requires from any upload scanner backend.

    Implementations live behind this protocol so the I1 synthetic fixture scanner, this milestone's
    unconfigured scanner and the operational scanner of S2-02/S6-04 stay interchangeable. A
    scanner answers about content, never about a path: it receives the bytes the caller already
    bounded, so it cannot be talked into reading another file, and it returns one closed verdict
    rather than free-form text. An implementation that cannot answer returns `UNKNOWN` or
    `UNAVAILABLE`; returning something that is not a `ScanVerdict` fails closed at the gate.
    """

    def scan(self, content: bytes) -> ScanVerdict:
        """Classify one bounded PDF payload.

        Args:
            content: The uploaded bytes, already gated on declared type and size. Untrusted input.

        Returns:
            The verdict for exactly these bytes; only `ScanVerdict.CLEAN` permits parsing.
        """
        ...


#: Alias for `PdfScanner`, so a caller that calls the seam a document scanner names the same thing.
#:
#: It is a type alias rather than a second protocol on purpose: one scanner contract means one
#: place to add an operational adapter and one place where a fail-closed mistake could be made.
DocumentScanner = PdfScanner


@runtime_checkable
class PdfParser(Protocol):
    """What the engine requires from any local PDF text parser backend.

    The parser owns the document-level rules the adapter cannot express from outside a reader:
    refuse encrypted documents, refuse active content, treat malformed structure as malformed, and
    enforce the page and time ceilings before extracting more text. It reads bytes and returns text;
    it stores nothing, opens no socket and runs no external program.
    """

    def parse(self, content: bytes) -> ParsedPdf:
        """Extract page texts from one scanned PDF payload.

        Args:
            content: The uploaded bytes, already gated on type, signature, size and scan verdict.

        Returns:
            One text entry per page, in page order, with the parser's identity.

        Raises:
            PdfPreviewError: With kind `ENCRYPTED`, `ACTIVE_CONTENT`, `MALFORMED`, `OVERSIZE` for
                the page ceiling or `TIMEOUT`. No refusal carries the document's bytes or text.
        """
        ...


@runtime_checkable
class PdfPreview(Protocol):
    """What the engine requires from any private PDF preview backend.

    One call takes the bounded upload and its declared media type and returns editable preview text
    with page locators, or one typed refusal the caller turns into paste fallback. The
    implementation runs the gates in the order this module documents; it writes no record, no event
    and no temporary file the caller has to clean.
    """

    def preview(self, content: bytes, *, declared_media_type: str) -> PreviewedDocument:
        """Preview one uploaded PDF.

        Args:
            content: The uploaded bytes, exactly as received and not yet parsed.
            declared_media_type: Media type the client declared for the upload. It is checked first
                and is never inferred from the bytes or from a file name.

        Returns:
            The editable preview text, its page locators, the page count and the parser identity.

        Raises:
            PdfPreviewError: With any `PreviewRefusal` kind. The caller maps every kind to edited
                text or paste fallback and keeps the rest of the form intact.
        """
        ...


def require_declared_pdf(declared_media_type: str) -> None:
    """Refuse an upload that the client did not declare as a PDF.

    The declared type is compared before the bytes are examined at all, so a text file, an image or
    an archive cannot reach a parser by carrying a PDF header. Media-type parameters are ignored and
    the type is compared case-insensitively, which is how browsers spell a normal upload.

    Args:
        declared_media_type: Media type from the request's `Content-Type`, untrusted and unchecked.

    Raises:
        PdfPreviewError: With kind `WRONG_MEDIA_TYPE` when the type before any parameter is not
            `application/pdf`. The submitted value is not copied into the refusal.
    """
    media_type = declared_media_type.split(";", 1)[0].strip().lower()
    if media_type != PDF_MEDIA_TYPE:
        raise PdfPreviewError(
            PreviewRefusal.WRONG_MEDIA_TYPE,
            WRONG_MEDIA_TYPE_MESSAGE,
            details={"field": "declared_media_type"},
        )


def require_pdf_signature(content: bytes) -> None:
    """Refuse a payload that does not begin with the PDF signature.

    This is the check that a declared `application/pdf` cannot satisfy on its own: a mismatched body
    is refused even though the client labelled it correctly (plan section 5, option B).

    Args:
        content: The uploaded bytes, exactly as received.

    Raises:
        PdfPreviewError: With kind `BAD_SIGNATURE` when the payload is shorter than the signature or
            starts with different bytes. The bytes are not copied into the refusal.
    """
    if not content.startswith(PDF_SIGNATURE):
        raise PdfPreviewError(
            PreviewRefusal.BAD_SIGNATURE,
            BAD_SIGNATURE_MESSAGE,
            details={"field": "content"},
        )


def require_pdf_size(content: bytes) -> None:
    """Refuse a payload larger than the approved PDF ceiling.

    Oversize input is refused rather than truncated or streamed through, because a shortened PDF
    would silently change the document the learner later confirms (plan section 5, option B).

    Args:
        content: The uploaded bytes, exactly as received.

    Raises:
        PdfPreviewError: With kind `OVERSIZE` and `field` `content` when the payload is longer than
            `MAX_PDF_BYTES`; exactly `MAX_PDF_BYTES` is accepted.
    """
    if len(content) > MAX_PDF_BYTES:
        raise PdfPreviewError(
            PreviewRefusal.OVERSIZE,
            OVERSIZE_FILE_MESSAGE,
            details={"field": "content", "limit": MAX_PDF_BYTES},
        )


def require_scan_verdict(verdict: ScanVerdict) -> None:
    """Refuse every scan verdict except a clean one.

    The default is refusal, which is what "fail closed" means in practice: a scanner that returns
    nothing usable, or something that is not a `ScanVerdict` at all, cannot accidentally unlock
    parsing. The identity comparison is deliberate — `ScanVerdict` is a `StrEnum`, so an equality
    test would accept the bare string `"clean"` from a sloppy adapter.

    Args:
        verdict: The verdict a `PdfScanner` returned for exactly these bytes.

    Raises:
        PdfPreviewError: With kind `MALICIOUS` for a malicious verdict and `SCAN_UNAVAILABLE` for
            every other value, including an unknown verdict, an unavailable scanner and a value
            outside the closed vocabulary.
    """
    if verdict is ScanVerdict.CLEAN:
        return
    if verdict is ScanVerdict.MALICIOUS:
        raise PdfPreviewError(
            PreviewRefusal.MALICIOUS,
            MALICIOUS_SCAN_MESSAGE,
            details={"field": "scan"},
        )
    raise PdfPreviewError(
        PreviewRefusal.SCAN_UNAVAILABLE,
        SCAN_UNAVAILABLE_MESSAGE,
        details={"field": "scan"},
    )


def require_page_bound(page_count: int) -> None:
    """Refuse a document with more pages than a preview will read.

    The count is read before any text is extracted, so a hundred-page document costs one page-tree
    walk instead of a full extraction (plan section 5, option B).

    Args:
        page_count: Pages the parser reported.

    Raises:
        ValueError: If the count is negative, which no page tree can produce and therefore marks a
            parser defect.
        PdfPreviewError: With kind `OVERSIZE`, `field` `pages` and the page ceiling as `limit` when
            the document has more than `MAX_PDF_PAGES` pages.
    """
    if page_count < 0:
        raise ValueError("a page count cannot be negative")
    if page_count > MAX_PDF_PAGES:
        raise PdfPreviewError(
            PreviewRefusal.OVERSIZE,
            OVERSIZE_PAGE_MESSAGE,
            details={"field": "pages", "limit": MAX_PDF_PAGES},
        )


def require_parse_seconds(elapsed_seconds: float) -> None:
    """Refuse a parse that has already outlived the approved time bound.

    Callers check this before extraction starts and after every page, which is what bounds the
    extraction loop without a thread, a signal or a subprocess. Exactly `MAX_PARSE_SECONDS` is
    accepted; only a longer parse is refused.

    Args:
        elapsed_seconds: Seconds since the parse began, read from the parser's injected clock.

    Raises:
        ValueError: If the elapsed time is negative, which a monotonic clock cannot report and
            therefore marks a clock defect.
        PdfPreviewError: With kind `TIMEOUT` when the elapsed time exceeds `MAX_PARSE_SECONDS`.
    """
    if elapsed_seconds < 0:
        raise ValueError("a parse clock must not run backwards")
    if elapsed_seconds > MAX_PARSE_SECONDS:
        raise PdfPreviewError(
            PreviewRefusal.TIMEOUT,
            PARSE_TIMEOUT_MESSAGE,
            details={"field": "seconds", "limit": int(MAX_PARSE_SECONDS)},
        )


def build_previewed_document(page_texts: Sequence[str], parser: str) -> PreviewedDocument:
    """Turn one parser's page texts into the preview text and its page locators.

    Normalisation happens exactly once, here, through `normalise_source_text`, so the offset space
    matches the one a saved span will use. The pages that carry text are joined with a single LF
    each; a page with no extracted text contributes neither text nor a locator, because a citation
    cannot address nothing, while the page count still reports every page the parser saw.

    Args:
        page_texts: Extracted text in page order, one entry per page as the parser returned it.
        parser: Parser identity to report, for example `pypdf 7.2.0`.

    Returns:
        The preview text, one locator per text-bearing page, the total page count, the parser
        identity and the UTF-8 byte count of the text.

    Raises:
        PdfPreviewError: With kind `IMAGE_ONLY` when no page carried text, `OVERSIZE` when the
            document has more pages than `MAX_PDF_PAGES` or its text exceeds
            `MAX_PREVIEW_TEXT_BYTES`, and `MALFORMED` when the extracted text cannot be encoded as
            UTF-8. No refusal carries the extracted text or the document's bytes.
    """
    normalised = [normalise_source_text(text) for text in page_texts]
    # The page ceiling is re-checked here so a caller cannot build a preview from raw page texts
    # without ever passing the parser's own gate.
    require_page_bound(len(normalised))
    pages: list[PageLocator] = []
    parts: list[str] = []
    offset = 0
    for page_number, text in enumerate(normalised, start=1):
        if not text:
            continue
        # Every page after the first is preceded by exactly the one LF that joins the parts.
        if pages:
            offset += 1
        pages.append(PageLocator(page_number=page_number, start=offset, end=offset + len(text)))
        parts.append(text)
        offset += len(text)
    if not pages:
        raise PdfPreviewError(
            PreviewRefusal.IMAGE_ONLY, IMAGE_ONLY_MESSAGE, details={"field": "text"}
        )
    text = "\n".join(parts)
    try:
        encoded = text.encode(PREVIEW_TEXT_ENCODING)
    except UnicodeEncodeError as error:
        raise PdfPreviewError(
            PreviewRefusal.MALFORMED, MALFORMED_MESSAGE, details={"field": "text"}
        ) from error
    if len(encoded) > MAX_PREVIEW_TEXT_BYTES:
        raise PdfPreviewError(
            PreviewRefusal.OVERSIZE,
            OVERSIZE_TEXT_MESSAGE,
            details={"field": "text", "limit": MAX_PREVIEW_TEXT_BYTES},
        )
    return PreviewedDocument(
        text=text,
        pages=tuple(pages),
        page_count=len(normalised),
        parser=parser,
        byte_count=len(encoded),
    )
