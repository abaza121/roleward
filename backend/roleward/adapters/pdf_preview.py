"""Local synthetic-fixture PDF preview adapter: fail-closed scan, bounded in-memory parse.

This is the I1 implementation of the `PdfPreview` port (plan I1.09, plan section 5 "Input
formats and safety" option B, PRD US-03 / S2-02). The milestone approves no operational scanner
and no real learner document, so this adapter has exactly one clean input: the committed synthetic
fixture whose SHA-256 it registers. Everything else is refused, and the refusal is the typed
`PdfPreviewError` the caller turns into edited text or paste fallback.

Fail-closed scanning
--------------------
`FixturePdfScanner` classifies content, never a path: it hashes the bytes it is given and returns
`clean` only for a digest that was explicitly registered at construction. An unregistered document
is `unknown`, an empty document is `unknown`, and a scanner with no registrations refuses
everything, so there is no code path on which a missing verdict becomes a clean one. The digest is
a content identity, which is why the fixture is approved by what it contains rather than by where
it is stored; a renamed copy of the same bytes is still the approved fixture and an edited file no
longer is.

No operational scanner, and that is the safe default
-----------------------------------------------------
This milestone configures no operational scanner, so the adapter also ships
`UnconfiguredDocumentScanner`: it implements the same `PdfScanner` port and answers `UNAVAILABLE`
for every payload. It holds no endpoint, binary path, credential or settings object and imports no
network, process or shell module, so it cannot execute or transmit a document at all. A stale
deployment built against it therefore refuses every private PDF instead of degrading to an
unscanned preview, which is the whole point of the fail-closed seam. `build_document_scanner` is
the small composition point: supply registered digests and it returns a `FixturePdfScanner`,
supply nothing and it returns the unconfigured scanner.

A future operational adapter is a new class behind the same `PdfScanner` protocol (S2-02/S6-04);
it must return `UNAVAILABLE` on any operational failure — an outage, a timeout, a malformed answer
or an unexpected exception — and it may never execute, render or otherwise act on document
content. That adapter is CP15/S2-02 residual work, recorded as such in
`docs/evidence/i5/cp15/limitations.md`.

Bounded, in-memory parsing
--------------------------
`PypdfTextParser` reads the pinned `pypdf 7.2.0` from an in-memory `io.BytesIO`, inside
`pypdf.apply_configuration(pypdf.Configuration(jbig2dec_binary=None))`. Setting `jbig2dec_binary` to
`None` is what stops the library from running an external `jbig2dec` process when a JBIG2 image
stream is present, so parsing cannot spawn a binary, reach the network or run a shell (I1.06
recorded this as the adapter's obligation).

The parser applies the port's rules in the documented order: an encrypted document is refused before
its pages are touched, the page count is read and bounded before any text is extracted, active
content is refused, and `require_parse_seconds` is checked before extraction starts and after every
page. `PyPdfError` and `DependencyError` both mean "the local parser cannot read these bytes" — the
first is a malformed or over-limit document, the second a stream whose decoder is deliberately
unavailable — so both become `malformed` rather than an escaped library exception. Any other
exception is a defect in this adapter and is not swallowed.

No temporary data, no evidence
------------------------------
Nothing is written: no record, no event, no cache, no log line and no temporary file. The module
imports no filesystem, network, process or persistence API, so a call cannot create a file that a
later `finally` would have to delete; the test suite asserts both the absence of those imports and
that the process's temporary-file constructors are never called, on success and on every refusal. A
rejected preview therefore leaves no evidence behind, and a clean one leaves only the value it
returns. No PDF bytes, file path, page text or scanner detail enters an exception: refusals use the
port's static messages and the `field`/`limit` details it permits.

What is deliberately not here
-----------------------------
No OCR, no image rendering, no decryption, no JavaScript evaluation, no attachment extraction, no
network scanner, no shell and no clock beyond the injected monotonic reading the time bound needs.
The fixture is synthetic; the adapter never sees a real CV in I1.
"""

from __future__ import annotations

import hashlib
import io
import time
from collections.abc import Callable, Iterable
from typing import Final

import pypdf
import pypdf.errors
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject

from roleward.engine.ports.pdf_preview import (
    ACTIVE_CONTENT_MESSAGE,
    ENCRYPTED_MESSAGE,
    MALFORMED_MESSAGE,
    ParsedPdf,
    PdfParser,
    PdfPreviewError,
    PdfScanner,
    PreviewedDocument,
    PreviewRefusal,
    ScanVerdict,
    build_previewed_document,
    require_declared_pdf,
    require_page_bound,
    require_parse_seconds,
    require_pdf_signature,
    require_pdf_size,
    require_scan_verdict,
)

#: SHA-256 of the one synthetic fixture this milestone approves, as raw bytes.
#:
#: It is `backend/tests/fixtures/i1_preview.pdf`, a generated two-page text PDF whose builder is
#: deterministic, so the test suite regenerates the same bytes and fails if the committed file ever
#: changes without the registration changing with it. Registering a digest — not a path, not a
#: name — is what keeps the clean verdict a property of the content rather than of where a caller
#: says the file came from.
SYNTHETIC_FIXTURE_SHA256: Final[str] = (
    "634d6c7222f1997182d114c2464c84ead98410a942e9642aca48442349faba4d"
)

#: Digests a bare `FixturePdfScanner` approves: the shipped synthetic fixture and nothing else.
APPROVED_FIXTURE_DIGESTS: Final[frozenset[str]] = frozenset({SYNTHETIC_FIXTURE_SHA256})

#: Parser identity every preview reports, taken from the pinned distribution rather than typed here.
PARSER_IDENTITY: Final[str] = f"pypdf {pypdf.__version__}"

#: Parser configuration the adapter must apply before reading untrusted bytes.
#:
#: `jbig2dec_binary=None` disables pypdf's optional external JBIG2 decoder, so no subprocess can be
#: started for a document that asks for it (I1.06 pin receipt; port module docstring).
PARSER_CONFIGURATION: Final[pypdf.Configuration] = pypdf.Configuration(jbig2dec_binary=None)

#: Length of a lowercase SHA-256 hex digest, the only registration format the scanner accepts.
_SHA256_HEX_LENGTH: Final[int] = 64

#: Hexadecimal digits a digest may contain.
_HEX_DIGITS: Final[frozenset[str]] = frozenset("0123456789abcdef")


class FixturePdfScanner:
    """Fail-closed scanner answering `clean` only for explicitly registered fixture digests.

    The shipped registration is `APPROVED_FIXTURE_DIGESTS`. A caller may inject another set — a test
    proving a particular fixture, for example — and an empty set is legal and refuses everything,
    which is the state an operational deployment starts in before a real scanner is configured.

    The scanner holds no path, opens no file and keeps no cache; a scan is a pure function of the
    bytes plus the immutable registration.
    """

    def __init__(self, approved_digests: Iterable[str] | None = None) -> None:
        """Register the digests this scanner may call clean.

        Args:
            approved_digests: SHA-256 hex digests of approved synthetic fixtures; `None` uses
                `APPROVED_FIXTURE_DIGESTS`. An empty iterable approves nothing.

        Raises:
            ValueError: If a digest is not a 64-character hexadecimal SHA-256 string, which is a
                registration defect rather than a scan outcome.
        """
        digests = APPROVED_FIXTURE_DIGESTS if approved_digests is None else approved_digests
        self._approved: frozenset[str] = _checked_digests(digests)

    def scan(self, content: bytes) -> ScanVerdict:
        """Classify one payload by its content identity.

        Args:
            content: Bytes the caller already gated on declared type and size. Untrusted input.

        Returns:
            `ScanVerdict.CLEAN` when the payload's SHA-256 is registered, otherwise
            `ScanVerdict.UNKNOWN` — never a guess and never a default of clean.
        """
        if not content:
            # An empty payload has a digest too, but it is not a document; refusing it explicitly
            # keeps the reason obvious even if someone ever registered that digest by mistake.
            return ScanVerdict.UNKNOWN
        digest = hashlib.sha256(content).hexdigest()
        return ScanVerdict.CLEAN if digest in self._approved else ScanVerdict.UNKNOWN


class UnconfiguredDocumentScanner:
    """Fail-closed scanner for a deployment with no operational scanner configured.

    No operational document scanner exists in this milestone, so the safe default is a scanner
    that refuses: every payload, whatever its bytes, gets `ScanVerdict.UNAVAILABLE`, which the
    port's scan gate turns into `SCAN_UNAVAILABLE` and therefore into paste fallback. A scanner
    outage in a later deployment must report exactly the same verdict, so this class is also the
    behaviour a future operational adapter has to fall back to instead of guessing.

    The class deliberately holds no endpoint, binary path, credential or settings object, and this
    module imports no network, process or shell module, so nothing here can execute, transmit or
    store the document it was handed. It takes no arguments, which is what lets a composition pick
    it as the safe default without configuring anything.
    """

    def scan(self, content: bytes) -> ScanVerdict:
        """Refuse one payload because no operational scanner is configured.

        Args:
            content: Bytes the caller already gated on declared type and size. They are not
                inspected, hashed or retained.

        Returns:
            `ScanVerdict.UNAVAILABLE` for every input, including an empty payload; never `CLEAN`.
        """
        del content
        return ScanVerdict.UNAVAILABLE


#: Alias naming the unconfigured scanner the way a composition may expect to call it.
UnconfiguredPdfScanner = UnconfiguredDocumentScanner


def build_document_scanner(approved_digests: Iterable[str] | None = None) -> PdfScanner:
    """Choose the scanner a composition may use for this milestone.

    The caller owns configuration: this factory takes the registered digests as an argument
    instead of reading settings, so the adapter module stays free of configuration, transport and
    environment access. With one or more digests it returns a `FixturePdfScanner` registered for
    exactly those; with `None` or an empty collection it returns `UnconfiguredDocumentScanner`,
    which refuses everything.

    Args:
        approved_digests: SHA-256 hex digests of approved synthetic fixtures, or `None` when the
            caller has registered none.

    Returns:
        A fixture scanner when at least one digest is registered, otherwise the unconfigured
        scanner that answers `UNAVAILABLE` for every payload.

    Raises:
        ValueError: If a supplied digest is not a 64-character hexadecimal SHA-256 string, which
            is a configuration defect rather than a scan outcome.
    """
    registered = () if approved_digests is None else tuple(approved_digests)
    if not registered:
        # No registration is not "approve nothing by default": it means no scanner is configured,
        # which must read as an outage rather than as a document-specific unknown verdict.
        return UnconfiguredDocumentScanner()
    return FixturePdfScanner(approved_digests=registered)


class PypdfTextParser:
    """Bounded local text extraction with the pinned `pypdf` distribution.

    The clock is injected so the time bound is proved deterministically instead of by sleeping: a
    test supplies scripted readings and observes exactly where the parser checks them. Production
    uses `time.monotonic`, which cannot run backwards and is unaffected by wall-clock adjustments.
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        """Bind the parser to one clock.

        Args:
            clock: Monotonic seconds source used only for the parse-time bound.
        """
        self._clock: Callable[[], float] = clock

    def parse(self, content: bytes) -> ParsedPdf:
        """Extract page texts from one scanned PDF payload within the port's bounds.

        Args:
            content: Bytes the caller gated on declared type, signature, size and a clean verdict.

        Returns:
            One text entry per page, in page order, with `PARSER_IDENTITY`.

        Raises:
            PdfPreviewError: With kind `ENCRYPTED` before any page is touched, `MALFORMED` when the
                document cannot be read, `ACTIVE_CONTENT` when it carries actions, JavaScript, a
                form, an embedded file or media, `OVERSIZE` past the page ceiling and `TIMEOUT`
                past the parse-time ceiling. No refusal carries the document's bytes or text.
        """
        started = self._clock()
        page_texts: list[str] = []
        try:
            # The configuration is applied for the whole read, so no later decode can re-enable the
            # external JBIG2 process the constructor disabled.
            with pypdf.apply_configuration(PARSER_CONFIGURATION):
                reader = pypdf.PdfReader(io.BytesIO(content))
                # An encrypted document is refused, not decrypted: there is no password to try and
                # decrypting untrusted input is exactly what the policy forbids.
                if reader.is_encrypted:
                    raise _encrypted()
                # The page count is readable without extracting text, so the ceiling is applied to
                # the whole document before any content stream is decoded (I1.06 proved this API).
                page_count = len(reader.pages)
                require_page_bound(page_count)
                if _carries_active_content(reader):
                    raise _active_content()
                # Checked once before the loop and once per page afterwards; together with the page
                # ceiling this bounds the extraction work without a thread or a subprocess.
                require_parse_seconds(self._clock() - started)
                for page in reader.pages:
                    page_texts.append(page.extract_text())
                    require_parse_seconds(self._clock() - started)
        except pypdf.errors.PyPdfError as error:
            # `PdfReadError` is the malformed base the card names; the same family also covers a
            # breached library limit and a stream error, which are the same learner outcome.
            raise _malformed() from error
        except pypdf.errors.DependencyError as error:
            # A stream whose decoder is deliberately unavailable (for example JBIG2 with the
            # external binary disabled) cannot be read here, so it is refused rather than processed.
            raise _malformed() from error
        return ParsedPdf(page_texts=tuple(page_texts), parser=PARSER_IDENTITY)


class FixturePdfPreview:
    """The local fixture implementation of the `PdfPreview` port (plan I1.09).

    One call runs the port's gates in order — declared type, signature, size, scan verdict — and
    only then hands the bytes to a parser and builds the preview. A bare instance refuses every
    document except the registered synthetic fixture; a caller may inject its own scanner and
    parser, which is how the tests prove each gate independently and how a later deployment swaps
    in an operational scanner without touching this class.
    """

    def __init__(
        self, *, scanner: PdfScanner | None = None, parser: PdfParser | None = None
    ) -> None:
        """Bind the preview to one scanner and one parser.

        Args:
            scanner: Scanner to consult; `None` uses `FixturePdfScanner`, which approves only the
                shipped synthetic fixture.
            parser: Parser to use; `None` uses `PypdfTextParser` with the monotonic clock.
        """
        self._scanner: PdfScanner = FixturePdfScanner() if scanner is None else scanner
        self._parser: PdfParser = PypdfTextParser() if parser is None else parser

    def preview(self, content: bytes, *, declared_media_type: str) -> PreviewedDocument:
        """Preview one uploaded PDF, or refuse it with one typed failure.

        Args:
            content: The uploaded bytes, exactly as received.
            declared_media_type: Media type the client declared for the upload.

        Returns:
            Editable preview text, page locators, the page count and the parser identity. Nothing is
            saved: I1.17/I1.19 persist the text after the learner confirms it.

        Raises:
            PdfPreviewError: With any `PreviewRefusal` kind. The caller maps every kind to edited
                text or paste fallback and never receives the bytes, a path or page text from it.
        """
        # The gates run in the one order the port documents; nothing reaches the parser before the
        # verdict is clean, and nothing reaches the scanner before type, signature and size pass.
        require_declared_pdf(declared_media_type)
        require_pdf_signature(content)
        require_pdf_size(content)
        require_scan_verdict(self._scanner.scan(content))
        parsed = self._parser.parse(content)
        return build_previewed_document(parsed.page_texts, parsed.parser)


def _checked_digests(digests: Iterable[str]) -> frozenset[str]:
    """Validate and freeze one set of approved fixture digests.

    Args:
        digests: Candidate SHA-256 hex digests.

    Returns:
        The digests lowercased and de-duplicated, so a registration compares case-insensitively but
        a comparison is still against exactly one spelling.

    Raises:
        ValueError: If a digest is not 64 hexadecimal characters, which would make the registration
            partial or ambiguous and is a defect at the construction site.
    """
    checked: set[str] = set()
    for digest in digests:
        normalised = digest.strip().lower()
        if len(normalised) != _SHA256_HEX_LENGTH or not set(normalised) <= _HEX_DIGITS:
            raise ValueError("an approved fixture digest must be a 64-character SHA-256 hex string")
        checked.add(normalised)
    return frozenset(checked)


def _resolve(value: object) -> object:
    """Follow one indirect reference so a dictionary check inspects the object itself.

    Args:
        value: A value read from a PDF dictionary, which may be an `IndirectObject`.

    Returns:
        The referenced object when the value is indirect, otherwise the value unchanged.
    """
    if isinstance(value, IndirectObject):
        return value.get_object()
    return value


#: Dictionary keys on one annotation mark that make it active content.
#:
#: `/A` is an action, `/AA` an additional-action hook, `/FS` a file specification that embeds a
#: file and the last three keys are media payloads a text-only preview never renders. The set is a
#: refusal list rather than an allowlist, so an unknown mark-up annotation still previews.
_ACTIVE_ANNOTATION_KEYS: Final[frozenset[str]] = frozenset(
    {"/A", "/AA", "/FS", "/RichMediaContent", "/Movie", "/Sound"}
)


def _carries_active_content(reader: pypdf.PdfReader) -> bool:
    """Report whether a document carries anything the preview would have to execute or extract.

    The walk is deliberately shallow and fail-closed: the catalogue, a page and an annotation are
    inspected one level deep, and a shape the walk cannot recognise is treated as active content
    rather than skipped. Actions, JavaScript, forms and embedded files are all refused because a
    preview shows text only; ignoring them silently is the behaviour plan section 5 forbids.

    Args:
        reader: Opened document, not yet text-extracted.

    Returns:
        True when the document must be refused, including when its catalogue or an annotation is not
        a dictionary the walk can inspect.
    """
    catalogue = _resolve(reader.trailer.get("/Root"))
    if not isinstance(catalogue, DictionaryObject):
        return True
    # `/OpenAction` runs something on open, `/AA` is an additional-action hook and `/AcroForm` may
    # carry field-level script or an XFA payload this preview cannot inspect safely.
    if "/OpenAction" in catalogue or "/AA" in catalogue or "/AcroForm" in catalogue:
        return True
    names = _resolve(catalogue.get("/Names"))
    if isinstance(names, DictionaryObject) and (
        "/JavaScript" in names or "/EmbeddedFiles" in names
    ):
        return True
    for page in reader.pages:
        if "/AA" in page:
            return True
        # The page's annotation array, as raw marks: any action or file specification among them
        # is active content, so the walk reads the array directly rather than through a helper that
        # might silently skip a shape.
        marks = _resolve(page.get("/Annots"))
        if marks is None:
            continue
        if not isinstance(marks, ArrayObject):
            return True
        for annotation in marks:
            resolved = _resolve(annotation)
            if not isinstance(resolved, DictionaryObject):
                return True
            # An action, a file specification or an embedded media payload on any annotation is
            # active content, whichever subtype claims it.
            if not _ACTIVE_ANNOTATION_KEYS.isdisjoint(resolved):
                return True
    return False


def _encrypted() -> PdfPreviewError:
    """Build the refusal for an encrypted document.

    Returns:
        The failure to raise at the call site; it carries no document detail.
    """
    return PdfPreviewError(
        PreviewRefusal.ENCRYPTED, ENCRYPTED_MESSAGE, details={"field": "content"}
    )


def _active_content() -> PdfPreviewError:
    """Build the refusal for a document with actions, JavaScript, a form, an embedded file or media.

    Returns:
        The failure to raise at the call site; it names no object, path or action text.
    """
    return PdfPreviewError(
        PreviewRefusal.ACTIVE_CONTENT, ACTIVE_CONTENT_MESSAGE, details={"field": "content"}
    )


def _malformed() -> PdfPreviewError:
    """Build the refusal for a document the local parser cannot read.

    Returns:
        The failure to raise at the call site; the library's message is chained as the cause for a
        server-side traceback but never copied into this message.
    """
    return PdfPreviewError(
        PreviewRefusal.MALFORMED, MALFORMED_MESSAGE, details={"field": "content"}
    )
