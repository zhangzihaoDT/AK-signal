"""Archived PDF text extraction using the repository's local Swift helper."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile

from ..io import ROOT

PDF_TEXT = ROOT / "scripts/validation/pdf_text.swift"


def extract_pdf_text(pdf: Path) -> str | None:
    if not Path(PDF_TEXT).exists():
        return None
    source = Path(pdf)
    temporary = None
    if source.suffix.lower() != ".pdf":
        temporary = source.with_name(source.name + ".pdf")
        temporary.write_bytes(source.read_bytes())
        source = temporary
    try:
        completed = subprocess.run(
            ["swift", str(PDF_TEXT), str(source)],
            capture_output=True, text=True, timeout=90,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    text = completed.stdout.strip()
    return text if completed.returncode == 0 and text else None


def extract_pdf_text_to_file(pdf: Path, text_path: Path) -> str:
    """Extract raw PDF text to a file, failing closed when extraction fails."""
    completed = subprocess.run(
        ["swift", str(PDF_TEXT), str(pdf)],
        capture_output=True, text=True, timeout=120, check=True,
    )
    text = completed.stdout
    text_path = Path(text_path)
    text_path.parent.mkdir(parents=True, exist_ok=True)
    text_path.write_text(text, encoding="utf-8")
    return text


def replay_pdf_text(documents):
    if not documents:
        return []
    with tempfile.TemporaryDirectory() as cache:
        completed = subprocess.run(
            ["swift", "-module-cache-path", cache, str(PDF_TEXT), "--batch", *map(str, documents)],
            capture_output=True, text=True, timeout=180, check=True,
        )
    return [(value or "").strip() for value in json.loads(completed.stdout)]


__all__ = ["PDF_TEXT", "extract_pdf_text", "extract_pdf_text_to_file", "replay_pdf_text"]
