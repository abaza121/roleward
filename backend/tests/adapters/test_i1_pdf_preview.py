"""Adapter tests for the private PDF preview boundary: gate order, bounds, refusals and cleanup.

Plan I1.09 (plan section 5 "Input formats and safety" option B, PRD US-03 / S2-02) requires the
declared media type, the PDF signature, the byte ceiling and the scan verdict to be checked before
any parser touches the upload; a clean synthetic document to yield editable preview text with page
locators; oversize, malicious, timed-out, active-content, encrypted, malformed and image-only
uploads to be refused with one typed failure the caller can turn into paste fallback; the page and
time bounds to be enforced by code; and no PDF bytes, file path, page text or scanner detail to
reach a response, a record or a log. The adapter writes nothing, so "no temporary file survives" is
proved by showing it has no filesystem or temporary-file path at all and that the process's
temporary-file constructors are never reached, on success and on every refusal.

The only clean input is a committed synthetic fixture. Its bytes are regenerated here by the same
deterministic builder, so the fixture, the registered SHA-256 and the expected page text can never
drift apart silently. Every other PDF is generated in memory in this module: an empty text page, a
drawing with no text, a JavaScript open action, a named JavaScript action, an embedded file, a file
attachment annotation, a page additional-action hook, a form, an RC4-encrypted copy and a truncated
document. Nothing is downloaded, nothing is a real CV and the suite's autouse network guard stays in
force.

What is deliberately not proved here
------------------------------------
Operational scanning is a later adapter behind the same `PdfScanner` protocol (S2-02/S6-04), so the
cases that need the scan gate satisfied — an encrypted, active, malformed or image-only document —
inject a scanner double that answers `clean` for exactly those bytes and then prove the parser gate.
That is the seam a real scanner will occupy, not a claim that one exists.
"""

from __future__ import annotations

import ast
import dataclasses
import hashlib
import inspect
import io
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast

import pypdf
import pypdf.errors
import pytest

from roleward.adapters.pdf_preview import (
    APPROVED_FIXTURE_DIGESTS,
    PARSER_CONFIGURATION,
    PARSER_IDENTITY,
    SYNTHETIC_FIXTURE_SHA256,
    FixturePdfPreview,
    FixturePdfScanner,
    PypdfTextParser,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.sources import normalise_source_text
from roleward.engine.ports.pdf_preview import (
    MAX_PARSE_SECONDS,
    MAX_PDF_BYTES,
    MAX_PDF_PAGES,
    MAX_PREVIEW_TEXT_BYTES,
    PDF_MEDIA_TYPE,
    PDF_SIGNATURE,
    PREVIEW_TEXT_ENCODING,
    REFUSAL_CODES,
    RETRYABLE_REFUSALS,
    PageLocator,
    ParsedPdf,
    PdfParser,
    PdfPreview,
    PdfPreviewError,
    PdfScanner,
    PreviewedDocument,
    PreviewRefusal,
    ScanVerdict,
    build_previewed_document,
    require_declared_pdf,
    require_page_bound,
    require_parse_seconds,
)
from roleward.engine.runtime.input_text import MAX_INPUT_TEXT_BYTES
from roleward.engine.runtime.input_text import TEXT_ENCODING as INPUT_TEXT_ENCODING

#: Backend root resolved from this file, so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: Port module the import and call scans read.
PORT_MODULE_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "engine" / "ports" / "pdf_preview.py"

#: Adapter module the import and call scans read.
ADAPTER_MODULE_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "adapters" / "pdf_preview.py"

#: The one committed synthetic fixture, resolved from this file rather than a working directory.
FIXTURE_PATH: Final[Path] = Path(__file__).resolve().parents[1] / "fixtures" / "i1_preview.pdf"

#: The committed fixture's bytes; read once because two parametrised tests reuse them.
FIXTURE_BYTES: Final[bytes] = FIXTURE_PATH.read_bytes()

#: PDF header plus the binary marker comment that follows it.
#:
#: ISO 32000-1 section 7.5.2 says a file containing binary data should follow the header line with a
#: comment holding at least four binary characters; the marker is why a reader never mistakes the
#: document for plain text. The trailing NUL is also what makes Git's binary heuristic treat the
#: fixture as binary, so a Windows checkout's `core.autocrlf` cannot rewrite its line endings: the
#: repository's `.gitattributes` policy covers JSON, TypeScript and the evaluations tree, and a
#: rewritten fixture would no longer match the SHA-256 the adapter registers.
PDF_HEADER: Final[bytes] = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\x00\n"

#: Page text of the approved fixture. ASCII only, one text line per page.
PAGE_TEXTS: Final[tuple[str, ...]] = (
    "Synthetic candidate summary: fixture data only.",
    "Synthetic experience: three years of made-up platform work.",
)

#: The preview text the fixture must produce: normalised page text joined with one LF each.
EXPECTED_TEXT: Final[str] = "\n".join(PAGE_TEXTS)

#: Modules neither the port nor the adapter may import.
#:
#: A filesystem, network, process or OCR import would give the preview a way to read or write
#: something other than the bytes it was handed; a persistence, transport or facade import would
#: couple a refused preview to evidence. The list is a prefix list, so `os` covers `os.path` and
#: `urllib.request` is refused while string-only helpers stay a deliberate omission, because neither
#: module parses a locator.
FORBIDDEN_IMPORT_PREFIXES: Final[tuple[str, ...]] = (
    "socket",
    "ssl",
    "http",
    "urllib",
    "ftplib",
    "smtplib",
    "httpx",
    "requests",
    "aiohttp",
    "asyncio",
    "subprocess",
    "os",
    "pathlib",
    "tempfile",
    "shutil",
    "glob",
    "PIL",
    "fitz",
    "pytesseract",
    "logging",
    "roleward.adapters.persistence",
    "roleward.adapters.llm",
    "roleward.api",
    "roleward.dev",
    "roleward.engine.runtime.facade",
)

#: Function names neither module may call, checked on the syntax tree rather than by reading code.
FORBIDDEN_CALLS: Final[frozenset[str]] = frozenset(
    {
        "open",
        "print",
        "write_bytes",
        "write_text",
        "unlink",
        "remove",
        "rmtree",
        "mkstemp",
        "system",
    }
)


def build_text_pdf(
    page_texts: Sequence[str],
    *,
    catalog_extra: str = "",
    page_extra: str = "",
    extra_objects: Sequence[bytes] = (),
    content_streams: Sequence[bytes] | None = None,
) -> bytes:
    """Assemble a deterministic synthetic text PDF with hooks for the active-content cases.

    The numbering is an invariant shared with every reference the produced bodies contain: object 1
    is the catalogue, object 2 the page tree, then a page followed by its content stream per page,
    the shared font object, and finally the caller's extra objects in order.

    Args:
        page_texts: ASCII page content, one single-line text run per page.
        catalog_extra: Extra dictionary entries appended to the catalogue, without a leading space
            supplied by the caller.
        page_extra: Extra dictionary entries appended to every page.
        extra_objects: Object bodies appended after the font, numbered from
            `_first_extra_object_number(len(page_texts))`.
        content_streams: Raw content streams overriding the text run per page, used for the
            image-only page.

    Returns:
        The complete file bytes. The same arguments always produce the same bytes, so the committed
        fixture can be regenerated and compared instead of trusted. `PDF_HEADER` carries the binary
        marker comment, so the fixture is not text Git may normalise.

    Raises:
        UnicodeEncodeError: If a page text contains a character Latin-1 cannot encode.
    """
    page_numbers = [3 + 2 * index for index in range(len(page_texts))]
    font_number = 3 + 2 * len(page_texts)
    kids = " ".join(f"{number} 0 R" for number in page_numbers)
    bodies: list[bytes] = [
        f"<< /Type /Catalog /Pages 2 0 R{catalog_extra} >>".encode("ascii"),
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_texts)} >>".encode("ascii"),
    ]
    for index, (page_number, page_text) in enumerate(zip(page_numbers, page_texts, strict=True)):
        stream = (
            content_streams[index]
            if content_streams is not None
            else f"BT /F1 12 Tf 20 100 Td ({page_text}) Tj ET".encode("latin-1")
        )
        bodies.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200]{page_extra} "
            f"/Resources << /Font << /F1 {font_number} 0 R >> >> "
            f"/Contents {page_number + 1} 0 R >>".encode("ascii")
        )
        # `/Length` must equal the raw stream length or a strict reader rejects the document.
        bodies.append(
            b"<< /Length "
            + str(len(stream)).encode("ascii")
            + b" >>\nstream\n"
            + stream
            + b"\nendstream"
        )
    bodies.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    bodies.extend(extra_objects)
    document = bytearray(PDF_HEADER)
    offsets: list[int] = []
    # Record each object's byte offset as it is written; the xref table must list exactly these.
    for number, body in enumerate(bodies, start=1):
        offsets.append(len(document))
        document += f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
    cross_reference_offset = len(document)
    document += f"xref\n0 {len(bodies) + 1}\n".encode("ascii")
    document += b"0000000000 65535 f \n"
    for offset in offsets:
        document += f"{offset:010d} 00000 n \n".encode("ascii")
    document += (
        f"trailer\n<< /Size {len(bodies) + 1} /Root 1 0 R >>\n"
        f"startxref\n{cross_reference_offset}\n%%EOF\n"
    ).encode("ascii")
    return bytes(document)


def _first_extra_object_number(page_count: int) -> int:
    """Return the object number `build_text_pdf` gives the first extra object.

    Args:
        page_count: Pages the document is built with.

    Returns:
        The first extra object's number, so a factory can reference it without hard-coding the
        object layout.
    """
    return 4 + 2 * page_count


class ScriptedClock:
    """Deterministic clock double: scripted readings in order, repeating the last one.

    Repeating the final reading keeps the call count meaningful: a test can assert exactly how many
    times the parser consulted the clock, and therefore whether text extraction began at all.

    Attributes:
        calls: The readings returned so far, in order.
    """

    def __init__(self, readings: Sequence[float]) -> None:
        """Bind the double to one non-empty scripted sequence.

        Args:
            readings: Readings to return in order.

        Raises:
            ValueError: If no readings were supplied, because then no bound could be proved.
        """
        if not readings:
            raise ValueError("a scripted clock needs at least one reading")
        self._readings: tuple[float, ...] = tuple(readings)
        self.calls: list[float] = []

    def __call__(self) -> float:
        """Return the next scripted reading, repeating the last one.

        Returns:
            Seconds value for this reading.
        """
        value = self._readings[min(len(self.calls), len(self._readings) - 1)]
        self.calls.append(value)
        return value


class RecordingScanner:
    """Scanner double that records every payload and always returns one scripted verdict."""

    def __init__(self, verdict: ScanVerdict) -> None:
        """Bind the double to the verdict it will return.

        Args:
            verdict: Verdict returned for every scanned payload.
        """
        self.verdict: ScanVerdict = verdict
        self.calls: list[bytes] = []

    def scan(self, content: bytes) -> ScanVerdict:
        """Record one payload and answer with the scripted verdict.

        Args:
            content: Payload the adapter is asking about.

        Returns:
            The scripted verdict.
        """
        self.calls.append(content)
        return self.verdict


class BrokenScanner:
    """Scanner double that answers with a value outside the closed verdict vocabulary.

    A defective or half-migrated scanner adapter is exactly the case the gate must fail closed on,
    so the test breaks the protocol on purpose: the value is whatever the caller scripted and the
    cast only states that this double deliberately hands the gate something a real one would not.
    """

    def __init__(self, answer: object) -> None:
        """Bind the double to the non-verdict value it will return.

        Args:
            answer: Value the scanner will answer with, for example the bare string `"clean"`.
        """
        self._answer: object = answer
        self.calls: list[bytes] = []

    def scan(self, content: bytes) -> ScanVerdict:
        """Record one payload and answer with the scripted value, whatever its type.

        Args:
            content: Payload the adapter is asking about.

        Returns:
            The scripted value cast to the declared verdict type, so it reaches the gate unchanged.
        """
        self.calls.append(content)
        return cast(ScanVerdict, self._answer)


class CleanScanner:
    """Scanner double that answers clean for exactly the bytes a test hands it."""

    def scan(self, content: bytes) -> ScanVerdict:
        """Answer clean so a test can reach the parser gate in isolation.

        Args:
            content: Payload being scanned; deliberately not inspected.

        Returns:
            `ScanVerdict.CLEAN`.
        """
        del content
        return ScanVerdict.CLEAN


class RecordingParser:
    """Parser double that records a call and fails, so a test can prove it was not reached."""

    def __init__(self) -> None:
        """Start with an empty call log."""
        self.calls: list[bytes] = []

    def parse(self, content: bytes) -> ParsedPdf:
        """Record one call and fail loudly.

        Args:
            content: Payload the preview handed to the parser.

        Raises:
            AssertionError: Always, because the test asserting this call is a defect in the gate
                order.
        """
        self.calls.append(content)
        raise AssertionError("the parser must not be reached")


@dataclass(frozen=True, slots=True)
class RefusalCase:
    """One synthetic upload, the preview that must refuse it and the refusal it must produce.

    Attributes:
        label: Short test id naming the case.
        kind: Refusal the adapter must report.
        content: Uploaded bytes.
        declared_media_type: Media type the client declared.
        build_preview: Factory for a fresh preview, so a stateful clock is never shared between
            parametrised tests.
    """

    label: str
    kind: PreviewRefusal
    content: bytes
    declared_media_type: str
    build_preview: Callable[[], FixturePdfPreview]


def _pdf_with_open_action_javascript() -> bytes:
    """Build a valid text PDF whose catalogue runs JavaScript when it is opened.

    Returns:
        The document bytes.
    """
    return build_text_pdf(
        PAGE_TEXTS,
        catalog_extra=" /OpenAction << /S /JavaScript /JS (app.alert\\(1\\)) >>",
    )


def _pdf_with_named_javascript() -> bytes:
    """Build a valid text PDF whose catalogue holds a JavaScript name-tree entry.

    Returns:
        The document bytes.
    """
    action_number = _first_extra_object_number(len(PAGE_TEXTS))
    return build_text_pdf(
        PAGE_TEXTS,
        catalog_extra=f" /Names << /JavaScript << /Names [(init) {action_number} 0 R] >> >>",
        extra_objects=(b"<< /S /JavaScript /JS (app.alert\\(1\\)) >>",),
    )


def _pdf_with_embedded_file() -> bytes:
    """Build a valid text PDF that carries an embedded file in its name tree.

    Returns:
        The document bytes.
    """
    filespec_number = _first_extra_object_number(len(PAGE_TEXTS))
    return build_text_pdf(
        PAGE_TEXTS,
        catalog_extra=(
            f" /Names << /EmbeddedFiles << /Names [(note.txt) {filespec_number} 0 R] >> >>"
        ),
        extra_objects=(
            f"<< /Type /Filespec /F (note.txt) /EF << /F {filespec_number + 1} 0 R >> >>".encode(
                "ascii"
            ),
            b"<< /Type /EmbeddedFile /Length 9 >>\nstream\nsynthetic\nendstream",
        ),
    )


def _pdf_with_file_attachment_annotation() -> bytes:
    """Build a valid text PDF with a file-attachment annotation on every page.

    Returns:
        The document bytes.
    """
    annotation_number = _first_extra_object_number(len(PAGE_TEXTS))
    return build_text_pdf(
        PAGE_TEXTS,
        page_extra=f" /Annots [{annotation_number} 0 R]",
        extra_objects=(
            b"<< /Type /Annot /Subtype /FileAttachment /Rect [0 0 10 10] "
            b"/FS << /Type /Filespec /F (note.txt) >> >>",
        ),
    )


def _pdf_with_page_additional_action() -> bytes:
    """Build a valid text PDF whose pages carry an additional-action hook.

    Returns:
        The document bytes.
    """
    action_number = _first_extra_object_number(len(PAGE_TEXTS))
    return build_text_pdf(
        PAGE_TEXTS,
        page_extra=f" /AA << /O {action_number} 0 R >>",
        extra_objects=(b"<< /S /JavaScript /JS (app.alert\\(1\\)) >>",),
    )


def _pdf_with_annotation_additional_action() -> bytes:
    """Build a valid text PDF whose widget mark carries an additional-action hook.

    Returns:
        The document bytes.
    """
    mark_number = _first_extra_object_number(len(PAGE_TEXTS))
    return build_text_pdf(
        PAGE_TEXTS,
        page_extra=f" /Annots [{mark_number} 0 R]",
        extra_objects=(
            f"<< /Type /Annot /Subtype /Widget /Rect [0 0 10 10] "
            f"/AA << /O {mark_number + 1} 0 R >> >>".encode("ascii"),
            b"<< /S /JavaScript /JS (app.alert\\(1\\)) >>",
        ),
    )


def _pdf_with_form() -> bytes:
    """Build a valid text PDF that carries an interactive form dictionary.

    Returns:
        The document bytes.
    """
    return build_text_pdf(PAGE_TEXTS, catalog_extra=" /AcroForm << /Fields [] >>")


def _encrypted_pdf(content: bytes) -> bytes:
    """Encrypt one PDF with a synthetic password through the pinned writer.

    Args:
        content: Clear document bytes.

    Returns:
        The encrypted document bytes; the library marks the result as encrypted and withholds page
        text until it is decrypted.
    """
    writer = pypdf.PdfWriter()
    writer.append(pypdf.PdfReader(io.BytesIO(content)))
    writer.encrypt("synthetic-password")
    target = io.BytesIO()
    writer.write(target)
    return target.getvalue()


#: Every active-content document, named by the feature it carries.
ACTIVE_CONTENT_FIXTURES: Final[tuple[tuple[str, bytes], ...]] = (
    ("open_action_javascript", _pdf_with_open_action_javascript()),
    ("named_javascript", _pdf_with_named_javascript()),
    ("embedded_file", _pdf_with_embedded_file()),
    ("file_attachment_annotation", _pdf_with_file_attachment_annotation()),
    ("annotation_additional_action", _pdf_with_annotation_additional_action()),
    ("page_additional_action", _pdf_with_page_additional_action()),
    ("interactive_form", _pdf_with_form()),
)

#: A payload with no PDF signature, used for the signature gate.
NOT_A_PDF: Final[bytes] = b"PK\x03\x04synthetic-archive-body"

#: A payload over the byte ceiling whose first bytes are a valid signature, so only size can refuse.
OVERSIZE_UPLOAD: Final[bytes] = PDF_SIGNATURE + b"\0" * MAX_PDF_BYTES

#: A structurally valid two-page PDF that is deliberately not the registered fixture.
UNREGISTERED_PDF: Final[bytes] = build_text_pdf(
    ("Synthetic advert: platform engineer.", "Synthetic advert: data engineer.")
)

#: A clear fixture copy encrypted with a synthetic password.
ENCRYPTED_FIXTURE: Final[bytes] = _encrypted_pdf(FIXTURE_BYTES)

#: A document with a PDF signature but no readable structure.
MALFORMED_PDF: Final[bytes] = b"%PDF-1.4\nnot a real document"

#: A valid document whose only page draws a filled rectangle, as an image-only scan extracts.
IMAGE_ONLY_PDF: Final[bytes] = build_text_pdf([""], content_streams=[b"0 0 200 100 re f"])


def _refusal_cases() -> tuple[RefusalCase, ...]:
    """Build one synthetic upload per refusal kind the adapter can produce.

    Returns:
        The cases in the order the gates can reach them, each with a fresh-preview factory. The
        encrypted, active-content, malformed and image-only cases inject a clean scanner double
        because they exist to prove the parser gate; the scan gate is proved separately by the
        fixture scanner and by the verdict cases.
    """
    return (
        RefusalCase(
            "wrong_media_type",
            PreviewRefusal.WRONG_MEDIA_TYPE,
            FIXTURE_BYTES,
            "text/plain",
            FixturePdfPreview,
        ),
        RefusalCase(
            "bad_signature",
            PreviewRefusal.BAD_SIGNATURE,
            NOT_A_PDF,
            PDF_MEDIA_TYPE,
            FixturePdfPreview,
        ),
        RefusalCase(
            "oversize",
            PreviewRefusal.OVERSIZE,
            OVERSIZE_UPLOAD,
            PDF_MEDIA_TYPE,
            FixturePdfPreview,
        ),
        RefusalCase(
            "scan_unknown",
            PreviewRefusal.SCAN_UNAVAILABLE,
            UNREGISTERED_PDF,
            PDF_MEDIA_TYPE,
            FixturePdfPreview,
        ),
        RefusalCase(
            "scan_malicious",
            PreviewRefusal.MALICIOUS,
            FIXTURE_BYTES,
            PDF_MEDIA_TYPE,
            lambda: FixturePdfPreview(scanner=RecordingScanner(ScanVerdict.MALICIOUS)),
        ),
        RefusalCase(
            "scan_unavailable",
            PreviewRefusal.SCAN_UNAVAILABLE,
            FIXTURE_BYTES,
            PDF_MEDIA_TYPE,
            lambda: FixturePdfPreview(scanner=RecordingScanner(ScanVerdict.UNAVAILABLE)),
        ),
        RefusalCase(
            "encrypted",
            PreviewRefusal.ENCRYPTED,
            ENCRYPTED_FIXTURE,
            PDF_MEDIA_TYPE,
            lambda: FixturePdfPreview(scanner=CleanScanner()),
        ),
        RefusalCase(
            "active_content",
            PreviewRefusal.ACTIVE_CONTENT,
            _pdf_with_open_action_javascript(),
            PDF_MEDIA_TYPE,
            lambda: FixturePdfPreview(scanner=CleanScanner()),
        ),
        RefusalCase(
            "malformed",
            PreviewRefusal.MALFORMED,
            MALFORMED_PDF,
            PDF_MEDIA_TYPE,
            lambda: FixturePdfPreview(scanner=CleanScanner()),
        ),
        RefusalCase(
            "image_only",
            PreviewRefusal.IMAGE_ONLY,
            IMAGE_ONLY_PDF,
            PDF_MEDIA_TYPE,
            lambda: FixturePdfPreview(scanner=CleanScanner()),
        ),
        RefusalCase(
            "timeout",
            PreviewRefusal.TIMEOUT,
            FIXTURE_BYTES,
            PDF_MEDIA_TYPE,
            lambda: FixturePdfPreview(
                scanner=CleanScanner(),
                parser=PypdfTextParser(clock=ScriptedClock([0.0, 0.0, MAX_PARSE_SECONDS + 1.0])),
            ),
        ),
    )


#: Every refusal, for the typed-failure and redaction tests.
REFUSAL_CASES: Final[tuple[RefusalCase, ...]] = _refusal_cases()


def _refusal(preview: PdfPreview, content: bytes, declared_media_type: str) -> PdfPreviewError:
    """Preview one upload, requiring a typed refusal rather than a document.

    Args:
        preview: Preview under test.
        content: Uploaded bytes.
        declared_media_type: Media type the client declared.

    Returns:
        The refusal the preview raised.
    """
    with pytest.raises(PdfPreviewError) as caught:
        preview.preview(content, declared_media_type=declared_media_type)
    return caught.value


def _imported_modules(path: Path) -> set[str]:
    """Return every absolute module name one source file imports.

    Args:
        path: Python source file to parse.

    Returns:
        Dotted module names, including the names inside a `from` import. Relative imports are
        resolved against the file's package, so a future relative import cannot hide from the scan.
    """
    package_parts = list(path.relative_to(BACKEND_ROOT).with_suffix("").parts[:-1])
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                # `level` counts dots: one dot is the file's own package.
                keep = len(package_parts) - (node.level - 1)
                base = ".".join([*package_parts[: max(keep, 0)], base]).rstrip(".")
            if not base:
                continue
            names.add(base)
            names.update(f"{base}.{alias.name}" for alias in node.names)
    return names


def _called_function_names(path: Path) -> set[str]:
    """Return every plain or attribute function name one source file calls.

    Args:
        path: Python source file to parse.

    Returns:
        Final call names, so `open(...)` and `path.write_bytes(...)` are both visible without
        reading the implementation.
    """
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name):
            names.add(node.func.id)
        elif isinstance(node.func, ast.Attribute):
            names.add(node.func.attr)
    return names


def test_committed_fixture_is_the_deterministic_build_and_the_registered_digest() -> None:
    """The committed PDF is the rebuilt bytes, is tiny, and is the scanner's registered digest."""
    rebuilt = build_text_pdf(PAGE_TEXTS)

    assert FIXTURE_BYTES == rebuilt
    assert hashlib.sha256(FIXTURE_BYTES).hexdigest() == SYNTHETIC_FIXTURE_SHA256
    assert APPROVED_FIXTURE_DIGESTS == frozenset({SYNTHETIC_FIXTURE_SHA256})
    assert len(FIXTURE_BYTES) < 2048


def test_clean_fixture_yields_editable_preview_with_page_locators() -> None:
    """A clean synthetic upload yields exact normalised text, page locators, count and parser."""
    document = FixturePdfPreview().preview(FIXTURE_BYTES, declared_media_type=PDF_MEDIA_TYPE)

    assert isinstance(document, PreviewedDocument)
    assert document.text == EXPECTED_TEXT
    assert document.text == normalise_source_text(document.text)
    assert document.page_count == len(PAGE_TEXTS)
    assert document.pages == (
        PageLocator(page_number=1, start=0, end=len(PAGE_TEXTS[0])),
        PageLocator(
            page_number=2,
            start=len(PAGE_TEXTS[0]) + 1,
            end=len(EXPECTED_TEXT),
        ),
    )
    assert [document.text[page.start : page.end] for page in document.pages] == list(PAGE_TEXTS)
    assert "\n".join(document.text[page.start : page.end] for page in document.pages) == (
        document.text
    )
    assert document.byte_count == len(EXPECTED_TEXT.encode("utf-8"))
    assert document.parser == PARSER_IDENTITY == f"pypdf {pypdf.__version__}" == "pypdf 7.2.0"


def test_preview_text_is_ingestible_private_text() -> None:
    """The preview's text ceiling, encoding and parser identity match the pinned contracts."""
    assert MAX_PREVIEW_TEXT_BYTES == MAX_INPUT_TEXT_BYTES == 128 * 1024
    assert PREVIEW_TEXT_ENCODING == INPUT_TEXT_ENCODING == "utf-8"
    assert PARSER_CONFIGURATION.jbig2dec_binary is None


def test_declared_media_type_is_gated_before_every_other_gate() -> None:
    """A non-PDF type is refused before signature, size, scan or parse, even for hostile bytes."""
    scanner = RecordingScanner(ScanVerdict.CLEAN)
    parser = RecordingParser()
    preview = FixturePdfPreview(scanner=scanner, parser=parser)

    error = _refusal(preview, OVERSIZE_UPLOAD, "text/plain")

    assert error.kind is PreviewRefusal.WRONG_MEDIA_TYPE
    assert error.code is ErrorCode.INVALID_DOCUMENT
    assert dict(error.details) == {"field": "declared_media_type"}
    assert scanner.calls == []
    assert parser.calls == []


def test_declared_media_type_accepts_pdf_spellings_and_refuses_anything_else() -> None:
    """Only the PDF type, in any case and with parameters, passes the first gate."""
    accepted = (
        "application/pdf",
        "APPLICATION/PDF",
        " application/pdf ",
        "application/pdf; charset=binary",
        "Application/PDF;name=fixture.pdf",
    )
    refused = (
        "",
        "text/plain",
        "image/png",
        "application/octet-stream",
        "application/pdfx",
        "application/pdf, text/plain",
        "application/zip",
    )

    for media_type in accepted:
        require_declared_pdf(media_type)
    for media_type in refused:
        with pytest.raises(PdfPreviewError) as caught:
            require_declared_pdf(media_type)
        assert caught.value.kind is PreviewRefusal.WRONG_MEDIA_TYPE
        assert media_type == "" or media_type not in caught.value.message


def test_signature_is_gated_before_size_scan_and_parse() -> None:
    """A body without the PDF signature is refused before its size, verdict or parser matters."""
    scanner = RecordingScanner(ScanVerdict.CLEAN)
    parser = RecordingParser()
    preview = FixturePdfPreview(scanner=scanner, parser=parser)

    oversize_non_pdf = NOT_A_PDF + b"\0" * MAX_PDF_BYTES
    error = _refusal(preview, oversize_non_pdf, PDF_MEDIA_TYPE)
    truncated = _refusal(preview, PDF_SIGNATURE[:-1], PDF_MEDIA_TYPE)

    assert error.kind is PreviewRefusal.BAD_SIGNATURE
    assert dict(error.details) == {"field": "content"}
    assert truncated.kind is PreviewRefusal.BAD_SIGNATURE
    assert scanner.calls == []
    assert parser.calls == []


def test_size_is_gated_before_scan_and_parse() -> None:
    """A signed payload over the ceiling is refused without being scanned or parsed."""
    scanner = RecordingScanner(ScanVerdict.CLEAN)
    parser = RecordingParser()
    preview = FixturePdfPreview(scanner=scanner, parser=parser)

    error = _refusal(preview, OVERSIZE_UPLOAD, PDF_MEDIA_TYPE)

    assert error.kind is PreviewRefusal.OVERSIZE
    assert dict(error.details) == {"field": "content", "limit": MAX_PDF_BYTES}
    assert scanner.calls == []
    assert parser.calls == []


def test_size_ceiling_accepts_exactly_the_limit() -> None:
    """Exactly the approved byte ceiling is accepted and one byte more is refused."""
    padded = FIXTURE_BYTES + b"\n" * (MAX_PDF_BYTES - len(FIXTURE_BYTES))
    preview = FixturePdfPreview(
        scanner=FixturePdfScanner(approved_digests=[hashlib.sha256(padded).hexdigest()])
    )

    assert len(padded) == MAX_PDF_BYTES
    document = preview.preview(padded, declared_media_type=PDF_MEDIA_TYPE)
    assert document.text == EXPECTED_TEXT
    assert _refusal(preview, padded + b"\n", PDF_MEDIA_TYPE).kind is PreviewRefusal.OVERSIZE


@pytest.mark.parametrize(
    ("verdict", "expected"),
    (
        (ScanVerdict.UNKNOWN, PreviewRefusal.SCAN_UNAVAILABLE),
        (ScanVerdict.UNAVAILABLE, PreviewRefusal.SCAN_UNAVAILABLE),
        (ScanVerdict.MALICIOUS, PreviewRefusal.MALICIOUS),
    ),
    ids=("unknown", "unavailable", "malicious"),
)
def test_scan_gate_refuses_every_verdict_but_clean(
    verdict: ScanVerdict, expected: PreviewRefusal
) -> None:
    """No verdict but clean unlocks parsing, and the malicious verdict has its own refusal."""
    scanner = RecordingScanner(verdict)
    parser = RecordingParser()
    preview = FixturePdfPreview(scanner=scanner, parser=parser)

    error = _refusal(preview, FIXTURE_BYTES, PDF_MEDIA_TYPE)

    assert error.kind is expected
    assert scanner.calls == [FIXTURE_BYTES]
    assert parser.calls == []


def test_scan_gate_fails_closed_on_a_missing_or_invented_verdict() -> None:
    """A scanner answer outside the closed vocabulary is refused, never read as clean."""
    for answer in ("clean", None, "malicious", "", ScanVerdict.CLEAN.value):
        scanner = BrokenScanner(answer)
        parser = RecordingParser()
        preview = FixturePdfPreview(scanner=scanner, parser=parser)

        error = _refusal(preview, FIXTURE_BYTES, PDF_MEDIA_TYPE)

        assert error.kind is PreviewRefusal.SCAN_UNAVAILABLE
        assert scanner.calls == [FIXTURE_BYTES]
        assert parser.calls == []


def test_fixture_scanner_approves_registered_content_and_nothing_else() -> None:
    """The default scanner says clean only for the registered digest, never for a path or a name."""
    scanner = FixturePdfScanner()
    edited = FIXTURE_BYTES + b"\n"
    shorter = build_text_pdf((PAGE_TEXTS[0],))

    assert scanner.scan(FIXTURE_BYTES) is ScanVerdict.CLEAN
    assert scanner.scan(bytes(FIXTURE_BYTES)) is ScanVerdict.CLEAN
    assert scanner.scan(edited) is ScanVerdict.UNKNOWN
    assert scanner.scan(shorter) is ScanVerdict.UNKNOWN
    assert scanner.scan(b"") is ScanVerdict.UNKNOWN
    assert FixturePdfScanner(approved_digests=()).scan(FIXTURE_BYTES) is ScanVerdict.UNKNOWN
    # The registered digest is content identity, not a file name or a path.
    assert set(inspect.signature(FixturePdfScanner.scan).parameters) == {"self", "content"}


def test_scanner_registration_refuses_a_path_or_a_malformed_digest() -> None:
    """A registration is a SHA-256 digest, so a path or a short value cannot approve a document."""
    for registration in (str(FIXTURE_PATH), "fixture", SYNTHETIC_FIXTURE_SHA256[:-1]):
        with pytest.raises(ValueError):
            FixturePdfScanner(approved_digests=[registration])


def test_page_ceiling_is_enforced_before_any_text_is_extracted() -> None:
    """A document over the page ceiling is refused after one clock reading, before extraction."""
    clock = ScriptedClock([0.0, MAX_PARSE_SECONDS + 4.0])
    preview = FixturePdfPreview(scanner=CleanScanner(), parser=PypdfTextParser(clock=clock))
    page_texts = tuple(f"synthetic page {number}" for number in range(1, MAX_PDF_PAGES + 2))

    error = _refusal(preview, build_text_pdf(page_texts), PDF_MEDIA_TYPE)

    assert error.kind is PreviewRefusal.OVERSIZE
    assert dict(error.details) == {"field": "pages", "limit": MAX_PDF_PAGES}
    # One reading is the parse start. A second would mean the time gate ran first, and extraction
    # would need a third, so the single reading proves the page ceiling answered before both.
    assert clock.calls == [0.0]


def test_page_ceiling_accepts_exactly_the_limit() -> None:
    """Exactly the approved page count is accepted, with a locator for every page."""
    page_texts = tuple(f"synthetic page {number}" for number in range(1, MAX_PDF_PAGES + 1))

    document = FixturePdfPreview(scanner=CleanScanner()).preview(
        build_text_pdf(page_texts), declared_media_type=PDF_MEDIA_TYPE
    )

    assert document.page_count == MAX_PDF_PAGES
    assert [page.page_number for page in document.pages] == list(range(1, MAX_PDF_PAGES + 1))
    assert document.text == "\n".join(page_texts)


def test_parse_time_ceiling_accepts_exactly_the_limit() -> None:
    """A parse whose every reading is exactly the time ceiling is accepted."""
    clock = ScriptedClock([0.0, MAX_PARSE_SECONDS])
    preview = FixturePdfPreview(scanner=CleanScanner(), parser=PypdfTextParser(clock=clock))

    document = preview.preview(FIXTURE_BYTES, declared_media_type=PDF_MEDIA_TYPE)

    assert document.text == EXPECTED_TEXT
    assert clock.calls[1] == MAX_PARSE_SECONDS
    # One reading for the start, one after the page ceiling, and one after every extracted page.
    assert len(clock.calls) == 2 + len(PAGE_TEXTS)


def test_parse_time_ceiling_refuses_the_page_that_overruns() -> None:
    """The first reading past the ceiling refuses the document, so no later page is extracted."""
    clock = ScriptedClock([0.0, 0.5, MAX_PARSE_SECONDS + 0.001])
    preview = FixturePdfPreview(scanner=CleanScanner(), parser=PypdfTextParser(clock=clock))

    error = _refusal(preview, FIXTURE_BYTES, PDF_MEDIA_TYPE)

    assert error.kind is PreviewRefusal.TIMEOUT
    assert error.retryable is True
    assert dict(error.details) == {"field": "seconds", "limit": int(MAX_PARSE_SECONDS)}
    assert clock.calls == [0.0, 0.5, MAX_PARSE_SECONDS + 0.001]


def test_parse_seconds_gate_boundary_and_clock_defect() -> None:
    """The gate accepts the ceiling, refuses a longer parse and rejects a backwards clock."""
    require_parse_seconds(0.0)
    require_parse_seconds(MAX_PARSE_SECONDS)

    with pytest.raises(PdfPreviewError) as caught:
        require_parse_seconds(MAX_PARSE_SECONDS + 0.001)
    assert caught.value.kind is PreviewRefusal.TIMEOUT

    with pytest.raises(ValueError):
        require_parse_seconds(-0.001)


def test_page_bound_gate_boundary_and_parser_defect() -> None:
    """The page gate accepts the ceiling, refuses one page more and rejects a negative count."""
    require_page_bound(0)
    require_page_bound(MAX_PDF_PAGES)

    with pytest.raises(PdfPreviewError) as caught:
        require_page_bound(MAX_PDF_PAGES + 1)
    assert caught.value.kind is PreviewRefusal.OVERSIZE
    assert dict(caught.value.details) == {"field": "pages", "limit": MAX_PDF_PAGES}

    with pytest.raises(ValueError):
        require_page_bound(-1)


def test_encrypted_document_is_refused_rather_than_decrypted() -> None:
    """An encrypted upload is refused before any page text is reachable."""
    reader = pypdf.PdfReader(io.BytesIO(ENCRYPTED_FIXTURE))
    assert reader.is_encrypted is True
    preview = FixturePdfPreview(scanner=CleanScanner())

    error = _refusal(preview, ENCRYPTED_FIXTURE, PDF_MEDIA_TYPE)

    assert error.kind is PreviewRefusal.ENCRYPTED
    assert error.retryable is False
    assert "synthetic-password" not in error.message


@pytest.mark.parametrize(
    ("label", "content"),
    ACTIVE_CONTENT_FIXTURES,
    ids=[label for label, _ in ACTIVE_CONTENT_FIXTURES],
)
def test_active_content_is_refused_instead_of_ignored(label: str, content: bytes) -> None:
    """A document with actions, JavaScript, a form or an attachment is refused, though it parses."""
    del label
    # The document is otherwise readable, so the refusal is about the active content, not structure.
    assert pypdf.PdfReader(io.BytesIO(content)).pages[0].extract_text() == PAGE_TEXTS[0]

    error = _refusal(FixturePdfPreview(scanner=CleanScanner()), content, PDF_MEDIA_TYPE)

    assert error.kind is PreviewRefusal.ACTIVE_CONTENT
    assert error.code is ErrorCode.POLICY_REJECTED


def test_malformed_document_is_refused_through_the_library_error_base() -> None:
    """A broken document becomes one typed refusal whose cause is the library's read error."""
    error = _refusal(FixturePdfPreview(scanner=CleanScanner()), MALFORMED_PDF, PDF_MEDIA_TYPE)

    assert error.kind is PreviewRefusal.MALFORMED
    assert isinstance(error.__cause__, pypdf.errors.PdfReadError)


def test_image_only_document_falls_back_to_paste() -> None:
    """A page that draws without text extracts to nothing and is refused, never previewed empty."""
    reader = pypdf.PdfReader(io.BytesIO(IMAGE_ONLY_PDF))
    assert reader.pages[0].extract_text() == ""

    error = _refusal(FixturePdfPreview(scanner=CleanScanner()), IMAGE_ONLY_PDF, PDF_MEDIA_TYPE)

    assert error.kind is PreviewRefusal.IMAGE_ONLY
    assert "paste" in error.message


def test_oversize_extraction_is_refused_through_the_parser() -> None:
    """A real document whose text exceeds the private-text ceiling is refused after extraction."""
    content = build_text_pdf(("x" * (MAX_PREVIEW_TEXT_BYTES + 1),))

    error = _refusal(FixturePdfPreview(scanner=CleanScanner()), content, PDF_MEDIA_TYPE)

    assert error.kind is PreviewRefusal.OVERSIZE
    assert dict(error.details) == {"field": "text", "limit": MAX_PREVIEW_TEXT_BYTES}


def test_a_blank_page_keeps_the_page_count_without_a_locator() -> None:
    """A partly scanned document reports every page but locates only the page with text."""
    content = build_text_pdf(
        PAGE_TEXTS,
        content_streams=[
            b"0 0 200 100 re f",
            f"BT /F1 12 Tf 20 100 Td ({PAGE_TEXTS[1]}) Tj ET".encode("latin-1"),
        ],
    )

    document = FixturePdfPreview(scanner=CleanScanner()).preview(
        content, declared_media_type=PDF_MEDIA_TYPE
    )

    assert document.text == PAGE_TEXTS[1]
    assert document.page_count == 2
    assert [page.page_number for page in document.pages] == [2]
    assert document.text[document.pages[0].start : document.pages[0].end] == PAGE_TEXTS[1]


@pytest.mark.parametrize("case", REFUSAL_CASES, ids=[case.label for case in REFUSAL_CASES])
def test_each_refusal_is_the_documented_typed_failure(case: RefusalCase) -> None:
    """Every synthetic upload is refused with its closed kind, D-06 code and retry decision."""
    error = _refusal(case.build_preview(), case.content, case.declared_media_type)

    assert error.kind is case.kind
    assert error.code is REFUSAL_CODES[case.kind]
    assert error.retryable is (case.kind in RETRYABLE_REFUSALS)


def test_refusal_vocabulary_maps_every_kind_to_one_code_and_retry_decision() -> None:
    """The refusal table is complete, so no new kind can reach the API without a mapping row."""
    expected_codes = {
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

    assert dict(REFUSAL_CODES) == expected_codes
    assert RETRYABLE_REFUSALS == {
        PreviewRefusal.SCAN_UNAVAILABLE,
        PreviewRefusal.TIMEOUT,
    }
    for kind in PreviewRefusal:
        refusal = PdfPreviewError(kind, "a safe refusal")
        assert refusal.code is expected_codes[kind]
        assert refusal.retryable is (kind in RETRYABLE_REFUSALS)


def test_refusal_details_are_limited_to_field_and_limit() -> None:
    """A refusal cannot carry another D-06 detail such as a record id or a usage block."""
    assert PdfPreviewError.detail_keys == frozenset({"field", "limit"})

    for key in ("record_id", "usage", "operation", "expected_version", "actual_version"):
        with pytest.raises(ValueError):
            PdfPreviewError(PreviewRefusal.MALFORMED, "a safe refusal", details={key: "x"})


@pytest.mark.parametrize("case", REFUSAL_CASES, ids=[case.label for case in REFUSAL_CASES])
def test_every_refusal_carries_no_bytes_path_page_text_or_scanner_detail(
    case: RefusalCase,
) -> None:
    """A refusal states the rule and at most a field and a limit, never anything about the file."""
    error = _refusal(case.build_preview(), case.content, case.declared_media_type)
    rendered = " ".join(
        [error.message, *(str(value) for value in error.details.values()), *error.args]
    )

    for needle in (
        "Synthetic candidate",
        "made-up platform work",
        "i1_preview",
        ".pdf",
        "tests",
        "fixtures",
        SYNTHETIC_FIXTURE_SHA256,
        "%PDF",
        "pypdf",
        "jbig2dec",
        "synthetic-password",
        "app.alert",
        "note.txt",
        "clamav",
    ):
        assert needle not in rendered
    assert set(error.details) <= {"field", "limit"}
    assert all(not isinstance(argument, bytes) for argument in error.args)


def test_preview_result_carries_no_blob_path_or_parser_configuration() -> None:
    """A successful preview exposes text and locators only: no bytes, no path, no setting dump."""
    document = FixturePdfPreview().preview(FIXTURE_BYTES, declared_media_type=PDF_MEDIA_TYPE)
    values = [getattr(document, field.name) for field in dataclasses.fields(document)]

    assert not any(isinstance(value, (bytes, bytearray, Path)) for value in values)
    assert not hasattr(document, "path")
    assert "i1_preview" not in document.text
    assert "jbig2" not in document.parser


def test_result_builder_normalises_line_endings_once_and_skips_empty_pages() -> None:
    """The builder normalises CRLF, keeps the page count and gives no locator to a blank page."""
    document = build_previewed_document(("first\r\nline", "", "second\rline"), "synthetic parser")

    assert document.text == "first\nline\nsecond\nline"
    assert document.page_count == 3
    assert [page.page_number for page in document.pages] == [1, 3]
    assert [document.text[page.start : page.end] for page in document.pages] == [
        "first\nline",
        "second\nline",
    ]
    assert document.byte_count == len(document.text.encode("utf-8"))


def test_result_builder_refuses_an_image_only_document() -> None:
    """No extracted text anywhere is the image-only refusal, not an empty clean preview."""
    with pytest.raises(PdfPreviewError) as caught:
        build_previewed_document(("", ""), "synthetic parser")

    assert caught.value.kind is PreviewRefusal.IMAGE_ONLY


def test_result_builder_refuses_oversize_text_and_accepts_exactly_the_limit() -> None:
    """The text ceiling is inclusive, and one byte more is refused rather than truncated."""
    document = build_previewed_document(("x" * MAX_PREVIEW_TEXT_BYTES,), "synthetic parser")
    assert document.byte_count == MAX_PREVIEW_TEXT_BYTES

    with pytest.raises(PdfPreviewError) as caught:
        build_previewed_document(("x" * (MAX_PREVIEW_TEXT_BYTES + 1),), "synthetic parser")

    assert caught.value.kind is PreviewRefusal.OVERSIZE
    assert dict(caught.value.details) == {"field": "text", "limit": MAX_PREVIEW_TEXT_BYTES}


def test_result_builder_rechecks_the_page_ceiling() -> None:
    """Raw page texts over the ceiling cannot bypass the page gate."""
    page_texts = tuple("page" for _ in range(MAX_PDF_PAGES + 1))

    with pytest.raises(PdfPreviewError) as caught:
        build_previewed_document(page_texts, "synthetic parser")

    assert caught.value.kind is PreviewRefusal.OVERSIZE
    assert dict(caught.value.details) == {"field": "pages", "limit": MAX_PDF_PAGES}


def test_result_builder_refuses_text_it_cannot_encode() -> None:
    """A lone surrogate cannot be stored as UTF-8, so it is refused as malformed."""
    with pytest.raises(PdfPreviewError) as caught:
        build_previewed_document(("\ud800",), "synthetic parser")

    assert caught.value.kind is PreviewRefusal.MALFORMED


def test_previewed_document_and_page_locator_reject_forged_values() -> None:
    """A caller cannot build a preview or a locator whose offsets do not add up."""
    valid = build_previewed_document(PAGE_TEXTS, "synthetic parser")
    # Each forgery is built inside the `with` block, because construction is what must fail.
    forgery_builders: tuple[Callable[[], PreviewedDocument], ...] = (
        lambda: dataclasses.replace(valid, byte_count=valid.byte_count + 1),
        lambda: dataclasses.replace(valid, text=f"{valid.text}\r\n"),
        lambda: dataclasses.replace(valid, pages=()),
        lambda: dataclasses.replace(valid, page_count=0),
        lambda: dataclasses.replace(valid, parser="  "),
        lambda: dataclasses.replace(valid, pages=(PageLocator(page_number=1, start=1, end=5),)),
        lambda: dataclasses.replace(
            valid, pages=(PageLocator(page_number=3, start=0, end=len(valid.text)),)
        ),
    )

    for build_forgery in forgery_builders:
        with pytest.raises(ValueError):
            _ = build_forgery()

    with pytest.raises(ValueError):
        PageLocator(page_number=0, start=0, end=1)
    with pytest.raises(ValueError):
        PageLocator(page_number=1, start=2, end=2)


def test_adapter_classes_satisfy_their_ports() -> None:
    """The shipped implementations are interchangeable behind the three port protocols."""
    assert isinstance(FixturePdfScanner(), PdfScanner)
    assert isinstance(PypdfTextParser(), PdfParser)
    assert isinstance(FixturePdfPreview(), PdfPreview)


def test_parser_disables_the_external_jbig2_binary_while_reading() -> None:
    """The jbig2dec setting is off in the configuration in force when the reader is built."""
    real_reader = pypdf.PdfReader
    observed: list[str | None] = []

    def observing_reader(stream: io.BytesIO) -> pypdf.PdfReader:
        """Record the configuration in force, then build the real reader."""
        observed.append(pypdf.get_configuration().jbig2dec_binary)
        return real_reader(stream)

    before = pypdf.get_configuration().jbig2dec_binary
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pypdf, "PdfReader", observing_reader)
        PypdfTextParser().parse(FIXTURE_BYTES)

    assert PARSER_CONFIGURATION.jbig2dec_binary is None
    assert observed == [None]
    # The context manager restores the caller's configuration instead of leaking ours.
    assert pypdf.get_configuration().jbig2dec_binary == before


def test_module_imports_stay_inside_the_local_preview_boundary() -> None:
    """Neither module imports a filesystem, network, process, OCR or persistence dependency."""
    imported = _imported_modules(PORT_MODULE_PATH) | _imported_modules(ADAPTER_MODULE_PATH)

    for prefix in FORBIDDEN_IMPORT_PREFIXES:
        offenders = [name for name in imported if name == prefix or name.startswith(f"{prefix}.")]
        assert offenders == []
    # The engine's port stays free of the pinned parser, so the contract is transport-free.
    assert not [name for name in _imported_modules(PORT_MODULE_PATH) if name.startswith("pypdf")]
    assert "pypdf" in imported


def test_modules_call_no_filesystem_or_output_function_and_expose_no_write_path() -> None:
    """The preview cannot open, write or print, which is why no temporary file can survive it."""
    called = _called_function_names(PORT_MODULE_PATH) | _called_function_names(ADAPTER_MODULE_PATH)

    assert called & FORBIDDEN_CALLS == set()
    # Nothing public on the adapter but the preview itself: no save, commit or persist path exists.
    assert [name for name in vars(FixturePdfPreview) if not name.startswith("_")] == ["preview"]


def test_preview_creates_no_temporary_file_on_success_or_refusal() -> None:
    """Neither a clean preview nor any refusal reaches a temporary-file constructor."""
    calls: list[str] = []

    def refuse(name: str) -> Callable[..., object]:
        """Build a replacement constructor that records the name and refuses."""

        def replacement(*args: object, **kwargs: object) -> object:
            """Record one attempt to create temporary data."""
            del args, kwargs
            calls.append(name)
            raise AssertionError(f"the preview tried to create temporary data with {name}")

        return replacement

    with pytest.MonkeyPatch.context() as patch:
        for name in (
            "mkstemp",
            "mkdtemp",
            "NamedTemporaryFile",
            "TemporaryDirectory",
            "SpooledTemporaryFile",
        ):
            patch.setattr(tempfile, name, refuse(name))
        assert (
            FixturePdfPreview().preview(FIXTURE_BYTES, declared_media_type=PDF_MEDIA_TYPE).text
            == EXPECTED_TEXT
        )
        for case in REFUSAL_CASES:
            assert (
                _refusal(case.build_preview(), case.content, case.declared_media_type).kind
                is case.kind
            )

    assert calls == []
