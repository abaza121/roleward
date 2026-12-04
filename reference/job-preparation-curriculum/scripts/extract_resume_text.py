#!/usr/bin/env python3
"""Extract selectable text from a local resume PDF to stdout; no network/temp files.

Usage: python scripts/extract_resume_text.py '/path/to/CV.pdf'

Tries pdftotext (Poppler), then PyMuPDF (fitz), then pypdf. Exits nonzero
when no meaningful selectable text is found. Does not perform OCR.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys


def extract_pdf(path: Path) -> str:
    issues: list[str] = []
    try:
        process = subprocess.run(
            ["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        if process.returncode == 0 and process.stdout.strip():
            return process.stdout
        issues.append(f"pdftotext: {process.stderr.strip()[:250] or 'no selectable text'}")
    except (OSError, subprocess.TimeoutExpired) as exc:
        issues.append(f"pdftotext: {exc}")

    try:
        import fitz  # type: ignore[import-not-found]
        with fitz.open(path) as pdf:
            result = "\n\n".join(page.get_text(sort=True) for page in pdf)
        if result.strip():
            return result
        issues.append("PyMuPDF: no selectable text")
    except (ImportError, Exception) as exc:
        issues.append(f"PyMuPDF: {exc}")

    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]
        reader = PdfReader(str(path))
        result = "\n\n".join(page.extract_text() or "" for page in reader.pages)
        if result.strip():
            return result
        issues.append("pypdf: no selectable text")
    except (ImportError, Exception) as exc:
        issues.append(f"pypdf: {exc}")

    raise ValueError("No selectable text extracted. PDF may be scanned or encrypted. " + "; ".join(issues))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("resume_pdf", help="Local PDF path")
    args = parser.parse_args()
    path = Path(args.resume_pdf).expanduser()
    if not path.is_file():
        print(f"ERROR: PDF not found: {path}", file=sys.stderr)
        return 2
    if path.suffix.casefold() != ".pdf":
        print("ERROR: Input must be a .pdf file", file=sys.stderr)
        return 2
    try:
        text = extract_pdf(path)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(text, end="" if text.endswith("\n") else "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
