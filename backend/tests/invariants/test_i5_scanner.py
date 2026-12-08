"""Fail-closed invariants of the private document scanner seam (B5.06).

I1 built the seam: `PdfScanner` is the one scanner protocol, `ScanVerdict` the one verdict
vocabulary and `require_scan_verdict` the one gate, with `FixturePdfScanner` approving registered
synthetic content digests. What I1 left open is the operational side, and this module is its proof:
no operational scanner is configured in this milestone, and a deployment that has none must refuse
every document rather than preview it unscanned.

Each test pins one clause:

* **An unconfigured scanner refuses everything.** `UnconfiguredDocumentScanner` answers
  `UNAVAILABLE` for every payload — the registered fixture, an edited copy, an empty payload, a
  non-PDF — and the port's gate turns that into `SCAN_UNAVAILABLE`, so nothing reaches a parser.
* **The factory picks the safe default.** `build_document_scanner` returns the unconfigured
  scanner for `None` and for an empty registration, and a `FixturePdfScanner` when the caller
  supplies a digest. The caller owns configuration; the adapter reads no settings.
* **Only an identity-matched clean verdict unlocks parsing.** The gate compares identity, so a bare
  `"clean"` string, an empty value, `None` and an invented attribute all fail closed, and a clean
  verdict obtained for another document's bytes does not approve these bytes.
* **The fixture scanner classifies content, not a path or a name.** The same bytes under a
  different name stay clean and an edited copy stays unknown, because the digest is the identity.
* **Nothing in the adapter can execute or transmit.** A source-level scan of
  `adapters/pdf_preview.py` finds no process, shell, filesystem-write, network or dynamic-import
  module and no dynamic-import call, which is why a scanner can only classify bytes in memory.

Every case is synthetic and offline; the process-wide network guard stays in force.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable
from pathlib import Path
from typing import Final, cast

import pytest

from roleward.adapters.pdf_preview import (
    SYNTHETIC_FIXTURE_SHA256,
    FixturePdfPreview,
    FixturePdfScanner,
    UnconfiguredDocumentScanner,
    UnconfiguredPdfScanner,
    build_document_scanner,
)
from roleward.engine.ports.pdf_preview import (
    PDF_MEDIA_TYPE,
    DocumentScanner,
    PdfPreviewError,
    PdfScanner,
    PreviewRefusal,
    ScanVerdict,
    require_scan_verdict,
)

#: Backend root resolved from this file, so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: Adapter module the source-level no-execution scan reads.
ADAPTER_MODULE_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "adapters" / "pdf_preview.py"

#: The one committed synthetic fixture, resolved from this file rather than a working directory.
FIXTURE_PATH: Final[Path] = Path(__file__).resolve().parents[1] / "fixtures" / "i1_preview.pdf"

#: The committed fixture's bytes, which the scanner's registered digest identifies.
FIXTURE_BYTES: Final[bytes] = FIXTURE_PATH.read_bytes()

#: Payloads a scanner must classify without executing anything: the registered fixture, an edited
#: copy of it, an empty payload, a non-PDF and a PDF-shaped header with no document behind it.
SCANNED_PAYLOADS: Final[dict[str, bytes]] = {
    "registered fixture": FIXTURE_BYTES,
    "edited fixture": FIXTURE_BYTES + b"\n% edited after registration\n",
    "empty payload": b"",
    "not a pdf": b"just some bytes pretending to be a candidate summary\n",
    "bare header": b"%PDF-1.4\n",
}

#: Values a defective or half-migrated scanner can hand the gate, all of which must be refused.
#:
#: The bare string and the enum's own value are the interesting ones: `ScanVerdict` is a `StrEnum`,
#: so an equality test in the gate would accept both. The gate compares identity instead.
UNUSABLE_VERDICTS: Final[tuple[object, ...]] = (
    "clean",
    ScanVerdict.CLEAN.value,
    "",
    None,
    True,
    1,
    object(),
)

#: Modules the adapter may not import, because each one would give a scanner a way to act on the
#: document it was handed instead of only classifying the bytes in memory.
#:
#: The list is a prefix list, so `os` covers `os.system`/`os.popen` and `shutil` covers
#: `shutil.which`. `__import__` and `importlib` are checked separately as a dynamic-import path.
FORBIDDEN_IMPORT_PREFIXES: Final[tuple[str, ...]] = (
    "subprocess",
    "os",
    "shutil",
    "socket",
    "http",
    "urllib",
    "httpx",
    "requests",
    "aiohttp",
    "asyncio",
    "ssl",
    "ftplib",
    "smtplib",
    "importlib",
    "runpy",
)

#: Dynamic-import entry points the adapter may not reach, checked on the syntax tree.
FORBIDDEN_DYNAMIC_IMPORT_CALLS: Final[frozenset[str]] = frozenset(
    {"__import__", "import_module", "exec", "eval", "system", "popen", "which"}
)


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
        Final call names, so `__import__(...)` and `os.system(...)` are both visible without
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


def _refusal(verdict: object) -> PdfPreviewError:
    """Run the port's scan gate on one verdict, requiring a typed refusal rather than approval.

    Args:
        verdict: Value a scanner handed the gate, possibly outside the closed vocabulary.

    Returns:
        The refusal the gate raised.
    """
    with pytest.raises(PdfPreviewError) as caught:
        # The cast states only that this value reached the gate as a verdict, as a defective
        # scanner would hand it over; the gate must still refuse it.
        require_scan_verdict(cast(ScanVerdict, verdict))
    return caught.value


def test_an_unconfigured_scanner_refuses_every_document_as_unavailable() -> None:
    """Every payload, including the registered fixture, is refused as an unavailable scan."""
    scanner = UnconfiguredDocumentScanner()

    for label, content in SCANNED_PAYLOADS.items():
        assert scanner.scan(content) is ScanVerdict.UNAVAILABLE, label
        refusal = _refusal(scanner.scan(content))
        assert refusal.kind is PreviewRefusal.SCAN_UNAVAILABLE, label
        # A scan that could not be made is worth retrying; it is not a verdict about this file.
        assert refusal.retryable is True, label
    # It holds nothing to configure: a composition can pick it with no arguments at all.
    assert isinstance(scanner, PdfScanner)
    assert vars(scanner) == {}


def test_the_factory_returns_the_unconfigured_scanner_with_no_registered_digests() -> None:
    """No registration means no scanner, not a scanner that silently approves nothing."""
    unregistered: tuple[Iterable[str] | None, ...] = (None, (), [], frozenset())
    for registered in unregistered:
        scanner = build_document_scanner(registered)
        assert isinstance(scanner, UnconfiguredDocumentScanner)
        assert scanner.scan(FIXTURE_BYTES) is ScanVerdict.UNAVAILABLE
        # An approved fixture is refused precisely because no scanner exists to approve it.
        assert _refusal(scanner.scan(FIXTURE_BYTES)).kind is PreviewRefusal.SCAN_UNAVAILABLE
    # The alias and the factory's no-argument form name the same safe default.
    assert UnconfiguredPdfScanner is UnconfiguredDocumentScanner
    assert isinstance(build_document_scanner(), UnconfiguredDocumentScanner)


def test_the_factory_returns_the_fixture_scanner_with_a_registered_digest() -> None:
    """A caller that registers a digest gets the fixture scanner, and only for that digest."""
    scanner = build_document_scanner([SYNTHETIC_FIXTURE_SHA256])

    assert isinstance(scanner, FixturePdfScanner)
    assert scanner.scan(FIXTURE_BYTES) is ScanVerdict.CLEAN
    # Registration upper-cased still names the same content, so the caller's spelling is not a trap.
    assert (
        build_document_scanner([SYNTHETIC_FIXTURE_SHA256.upper()]).scan(FIXTURE_BYTES)
        is ScanVerdict.CLEAN
    )
    # Everything outside the registration stays a refusal rather than becoming a clean verdict.
    for label, content in SCANNED_PAYLOADS.items():
        if label == "registered fixture":
            continue
        assert scanner.scan(content) is ScanVerdict.UNKNOWN, label

    with pytest.raises(ValueError):
        build_document_scanner(["not-a-digest"])


def test_only_an_identity_matched_clean_verdict_unlocks_parsing() -> None:
    """The gate approves the clean member itself and refuses every other value."""
    require_scan_verdict(ScanVerdict.CLEAN)

    for verdict in UNUSABLE_VERDICTS:
        assert _refusal(verdict).kind is PreviewRefusal.SCAN_UNAVAILABLE, repr(verdict)
    # A malicious verdict is the one refusal a caller may describe as a policy rejection.
    assert _refusal(ScanVerdict.MALICIOUS).kind is PreviewRefusal.MALICIOUS
    assert _refusal(ScanVerdict.UNKNOWN).kind is PreviewRefusal.SCAN_UNAVAILABLE
    assert _refusal(ScanVerdict.UNAVAILABLE).kind is PreviewRefusal.SCAN_UNAVAILABLE


def test_a_clean_verdict_from_another_document_does_not_approve_these_bytes() -> None:
    """A verdict belongs to the bytes it was obtained for, so it cannot be carried over."""
    scanner = FixturePdfScanner([SYNTHETIC_FIXTURE_SHA256])
    other_content = b"%PDF-1.4\n% a different document entirely\n"

    # The clean verdict is about the fixture's content identity, so asking the scanner about
    # another document returns a refusal instead of reusing the earlier answer.
    assert scanner.scan(FIXTURE_BYTES) is ScanVerdict.CLEAN
    assert scanner.scan(other_content) is ScanVerdict.UNKNOWN
    # Same length, one flipped byte at the end: a different content identity, so still unknown.
    edited = bytearray(FIXTURE_BYTES)
    edited[-1] ^= 0xFF
    assert len(edited) == len(FIXTURE_BYTES)
    assert scanner.scan(bytes(edited)) is ScanVerdict.UNKNOWN
    # End to end, the approval the fixture earned never reaches the edited document: the gate
    # refuses these bytes before a parser is consulted.
    preview = FixturePdfPreview(scanner=scanner)
    for content in (other_content, bytes(edited)):
        with pytest.raises(PdfPreviewError) as caught:
            preview.preview(content, declared_media_type=PDF_MEDIA_TYPE)
        assert caught.value.kind is PreviewRefusal.SCAN_UNAVAILABLE
    assert preview.preview(FIXTURE_BYTES, declared_media_type=PDF_MEDIA_TYPE).text


def test_a_value_outside_the_closed_verdict_vocabulary_fails_closed() -> None:
    """A value that is not a `ScanVerdict` member is a refusal, never an approval."""
    for answer in UNUSABLE_VERDICTS:
        # The string spelling of the approving member is the dangerous case: it is not the member.
        assert not isinstance(answer, ScanVerdict), repr(answer)
        assert _refusal(answer).kind is PreviewRefusal.SCAN_UNAVAILABLE, repr(answer)
    # The vocabulary itself stays closed: nothing outside it is a verdict at all.
    assert {member.value for member in ScanVerdict} == {
        "clean",
        "malicious",
        "unknown",
        "unavailable",
    }
    assert DocumentScanner is PdfScanner


def test_the_fixture_scanner_classifies_content_not_path_or_filename() -> None:
    """The digest is the identity, so a rename keeps the verdict and an edit loses it."""
    scanner = FixturePdfScanner([SYNTHETIC_FIXTURE_SHA256])

    # The scanner's only input is bytes: it never sees FIXTURE_PATH, so a name cannot sway it.
    assert list(scanner.scan.__annotations__) == ["content", "return"]
    # The same content presented as a different object stays clean, because the digest is the
    # content's, not the object's identity, the caller's path or the caller's file name.
    same_content = bytes(bytearray(FIXTURE_BYTES))
    assert same_content is not FIXTURE_BYTES
    assert same_content == FIXTURE_BYTES
    assert scanner.scan(same_content) is ScanVerdict.CLEAN
    # An edited copy is no longer the registered content, whatever its file is called.
    edited = FIXTURE_BYTES.replace(b"fixture data only", b"fixture data only!")
    assert edited != FIXTURE_BYTES
    assert scanner.scan(edited) is ScanVerdict.UNKNOWN
    # A registration is a digest, so a path or a file name is refused at construction.
    for bad in (str(FIXTURE_PATH), "i1_preview.pdf", SYNTHETIC_FIXTURE_SHA256[:-1]):
        with pytest.raises(ValueError):
            FixturePdfScanner([bad])


def test_the_unconfigured_scanner_cannot_execute_or_transmit_content() -> None:
    """The adapter's source has no process, shell, network or dynamic-import path at all.

    The adapter may only classify bytes in memory and parse them with the pinned local library, so
    a source-level scan is the cheapest honest proof that it cannot act on a document: no
    `subprocess`, no `os.system`/`os.popen`, no `shutil.which`, no `socket`, `httpx` or `requests`,
    and no `__import__`/`importlib` that could hide such a module behind a string.
    """
    imported = _imported_modules(ADAPTER_MODULE_PATH)

    for prefix in FORBIDDEN_IMPORT_PREFIXES:
        offenders = [name for name in imported if name == prefix or name.startswith(f"{prefix}.")]
        assert offenders == [], prefix
    called = _called_function_names(ADAPTER_MODULE_PATH)
    assert called & FORBIDDEN_DYNAMIC_IMPORT_CALLS == set()
    # The scanner classes expose only `scan`, so there is no run, execute or send entry point.
    for scanner_class in (FixturePdfScanner, UnconfiguredDocumentScanner):
        public = [name for name in vars(scanner_class) if not name.startswith("_")]
        assert public == ["scan"], scanner_class.__name__
    # The imports that remain are the ones a memory-only classifier needs and nothing more.
    assert {"hashlib", "io"} <= imported
