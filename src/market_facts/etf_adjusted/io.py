"""Shared integrity, JSON, CSV and archive I/O for ETF adjusted assets."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from ..etf_adjusted_build import write_csv

ROOT = Path(__file__).resolve().parents[3]


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


sha = sha256
digest = sha256


def read_json(path: Path):
    return json.loads(Path(path).read_bytes())


def write_json(path: Path, value) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False
    ) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def rel(path: Path, base: Path) -> str:
    return str(Path(path).resolve().relative_to(Path(base).resolve()))


def compact(text: str) -> str:
    return "".join((text or "").split())


def checked_archive(root, relative, digest_value):
    """Resolve a relative archived file and verify its content digest."""
    root = Path(root).resolve()
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ValueError(f"evidence path must be relative: {relative}")
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"evidence outside archive: {relative}")
    if not isinstance(digest_value, str) or not re.fullmatch(r"[0-9a-f]{64}", digest_value):
        raise ValueError(f"missing or invalid SHA-256: {relative}")
    if not path.is_file() or sha256(path) != digest_value:
        raise ValueError(f"missing evidence or SHA-256 mismatch: {relative}")
    return path


def verify_file(path: Path, digest_value: str) -> Path:
    path = Path(path)
    if not isinstance(digest_value, str) or not re.fullmatch(r"[0-9a-f]{64}", digest_value):
        raise ValueError(f"missing or invalid SHA-256: {path}")
    if not path.is_file() or sha256(path) != digest_value:
        raise ValueError(f"file missing or SHA-256 mismatch: {path}")
    return path


__all__ = [
    "ROOT",
    "checked_archive",
    "compact",
    "digest",
    "read_json",
    "rel",
    "sha",
    "sha256",
    "utc_now",
    "verify_file",
    "write_csv",
    "write_json",
]
