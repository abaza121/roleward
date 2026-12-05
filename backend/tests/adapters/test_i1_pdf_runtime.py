"""Runtime pin check for the local PDF parser: version, licence, interpreter fit and page text.

I1.06 pins `pypdf` for the I1.09 private PDF preview adapter, which parses synthetic uploads on the
server behind a replaceable parser port. This module freezes what that pin rests on: the exact
version in `pyproject.toml` and `uv.lock`, the permissive licence the wheel declares, an interpreter
fit that needs no compiler or system library, and page-level text plus page count from a
deterministic in-memory PDF.

The PDF bytes come from `build_text_pdf` rather than a committed fixture, so no binary asset enters
the repository. Everything runs offline: the suite's autouse network guard stays in force and is
not opted out, so a parser that reached the network would fail here. One escape hatch is
configuration rather than code, and belongs to the I1.09 adapter: pypdf runs an external
`jbig2dec` binary for JBIG2 image streams when one is on `PATH`, so that adapter must build its
`pypdf.Configuration` with `jbig2dec_binary=None` before parsing untrusted input.
"""

from __future__ import annotations

import importlib.metadata
import io
import sys
from collections.abc import Sequence

import pypdf
import pypdf.errors
import pytest

#: Exact version pinned in both manifests; a bump changes the manifests and this constant together.
PINNED_PDF_PARSER_VERSION = "7.2.0"

#: Licence the pinned wheel declares. BSD-3-Clause is permissive, so no copyleft reaches the server.
PINNED_PDF_PARSER_LICENCE = "BSD-3-Clause"

#: Synthetic page content. ASCII only, because the builder writes an unembedded standard font.
SYNTHETIC_PAGE_TEXTS = (
    "Roleward synthetic candidate summary",
    "Roleward synthetic job advert",
)


def _pdf_object_bodies(page_texts: Sequence[str]) -> list[bytes]:
    """Render the PDF objects for one text page per entry, in object-number order.

    Args:
        page_texts: ASCII page content, one single-line text run per page.

    Returns:
        Object bodies ordered by object number, where the list index plus one is that number. The
        caller serialises them and writes the cross-reference table.

    Raises:
        UnicodeEncodeError: If a page text contains a character Latin-1 cannot encode.
    """
    # The numbering below is an invariant shared with every reference in these bodies: object 1 is
    # the catalogue, object 2 the page tree, then a page followed by its content stream per page,
    # and one shared font object last.
    page_numbers = [3 + 2 * index for index in range(len(page_texts))]
    font_number = 3 + 2 * len(page_texts)
    kids = " ".join(f"{number} 0 R" for number in page_numbers)
    bodies = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_texts)} >>".encode("ascii"),
    ]
    for page_number, page_text in zip(page_numbers, page_texts, strict=True):
        stream = f"BT /F1 12 Tf 20 100 Td ({page_text}) Tj ET".encode("latin-1")
        # One unembedded Helvetica resource keeps the page minimal while still yielding real text.
        bodies.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] "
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
    return bodies


def build_text_pdf(page_texts: Sequence[str]) -> bytes:
    """Assemble a synthetic text PDF whose cross-reference table needs no repair scan.

    Args:
        page_texts: ASCII page content, one text line per page, in document order.

    Returns:
        The complete file bytes. The same input always produces the same bytes, so callers can
        assert determinism without storing a binary fixture in the repository.

    Raises:
        UnicodeEncodeError: If a page text contains a character Latin-1 cannot encode.
    """
    bodies = _pdf_object_bodies(page_texts)
    document = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    # Record each object's byte offset as it is written; the xref table must list exactly these.
    for number, body in enumerate(bodies, start=1):
        offsets.append(len(document))
        document += f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
    cross_reference_offset = len(document)
    document += f"xref\n0 {len(bodies) + 1}\n".encode("ascii")
    # The format requires the free head entry first; every entry is exactly 20 bytes.
    document += b"0000000000 65535 f \n"
    for offset in offsets:
        document += f"{offset:010d} 00000 n \n".encode("ascii")
    document += (
        f"trailer\n<< /Size {len(bodies) + 1} /Root 1 0 R >>\n"
        f"startxref\n{cross_reference_offset}\n%%EOF\n"
    ).encode("ascii")
    return bytes(document)


def test_pinned_version_and_permissive_licence_are_installed() -> None:
    """The installed distribution matches the pinned version and declares a permissive licence."""
    package_metadata = importlib.metadata.metadata("pypdf")

    assert importlib.metadata.version("pypdf") == PINNED_PDF_PARSER_VERSION
    assert pypdf.__version__ == PINNED_PDF_PARSER_VERSION
    assert package_metadata["License-Expression"] == PINNED_PDF_PARSER_LICENCE


def test_pinned_parser_is_pure_python_and_dependency_free_on_this_interpreter() -> None:
    """The pin needs no compiler, system library or transitive runtime dependency on Python 3.14."""
    package_metadata = importlib.metadata.metadata("pypdf")
    requirements = importlib.metadata.requires("pypdf") or []
    installed_files = importlib.metadata.files("pypdf") or []

    # The floor is the library's declared minimum; the running interpreter must be at or above it.
    assert package_metadata["Requires-Python"] == ">=3.10"
    assert sys.version_info[:2] >= (3, 10)
    # Every requirement is an opt-in extra or gated to an interpreter below the supported floor,
    # so nothing else is installed with the parser here.
    unconditionally_required = [
        requirement
        for requirement in requirements
        if "extra ==" not in requirement and "python_version < '3.11'" not in requirement
    ]
    assert unconditionally_required == []
    # A pure-Python wheel ships no compiled extension, which is what makes the pin portable.
    compiled_suffixes = {".pyd", ".so", ".dylib"}
    compiled_files = [path for path in installed_files if path.suffix.lower() in compiled_suffixes]
    assert compiled_files == []


def test_synthetic_text_pdf_parses_to_page_level_text_and_page_count() -> None:
    """A deterministic in-memory PDF yields its exact page text and page count, locally."""
    pdf_bytes = build_text_pdf(SYNTHETIC_PAGE_TEXTS)

    assert build_text_pdf(SYNTHETIC_PAGE_TEXTS) == pdf_bytes
    reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))

    assert reader.is_encrypted is False
    assert len(reader.pages) == len(SYNTHETIC_PAGE_TEXTS)
    assert tuple(page.extract_text() for page in reader.pages) == SYNTHETIC_PAGE_TEXTS


def test_page_count_is_readable_before_any_text_extraction() -> None:
    """The page count is available without extracting text, so I1.09 can gate its page ceiling."""
    reader = pypdf.PdfReader(io.BytesIO(build_text_pdf(SYNTHETIC_PAGE_TEXTS)))

    assert len(reader.pages) == len(SYNTHETIC_PAGE_TEXTS)


def test_encrypted_input_is_flagged_and_withholds_its_text() -> None:
    """An encrypted document is reported as encrypted and refuses text until it is decrypted."""
    writer = pypdf.PdfWriter()
    writer.append(pypdf.PdfReader(io.BytesIO(build_text_pdf(SYNTHETIC_PAGE_TEXTS))))
    writer.encrypt("synthetic-password")
    encrypted_bytes = io.BytesIO()
    writer.write(encrypted_bytes)

    reader = pypdf.PdfReader(io.BytesIO(encrypted_bytes.getvalue()))

    assert reader.is_encrypted is True
    with pytest.raises(pypdf.errors.FileNotDecryptedError):
        reader.pages[0].extract_text()


def test_malformed_input_raises_one_catchable_read_error() -> None:
    """Empty and broken payloads raise the single `PdfReadError` base type that I1.09 can catch."""
    for payload in (b"", b"%PDF-1.4\nnot a real document"):
        with pytest.raises(pypdf.errors.PdfReadError):
            pypdf.PdfReader(io.BytesIO(payload))


def test_a_page_without_text_yields_an_empty_string_rather_than_an_error() -> None:
    """An image-only page extracts to empty text, the signal I1.09 must treat as unusable."""
    reader = pypdf.PdfReader(io.BytesIO(build_text_pdf([""])))

    assert reader.pages[0].extract_text() == ""
