"""Read-only ETF adjusted close store, backed by the V1.0 archived batch.

This module performs no collection, price adjustment, publishing or strategy work.
The manifest is a local integrity contract, not independent source certification.
"""
from __future__ import annotations

import csv
import hashlib
import json
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re


BASIS = "adjusted_etf_close"
METHOD = "qfq"
PIPELINE_VERSION = "1.0"


def _day(value):
    result = date.fromisoformat(value)
    if result.isoformat() != value:
        raise ValueError("date must be ISO YYYY-MM-DD")
    return result


def adjusted_manifest_path(root: Path, target: date) -> Path:
    """Resolve an exact dated batch; never use a latest or prior-date fallback."""
    return Path(root) / "data/sources/etf_adjusted/v1.0" / target.strftime("%Y%m%d") / "manifest.json"


def _checked_file(batch: Path, relative, sha256) -> Path:
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ValueError("store requires relative file paths")
    path = (batch / relative).resolve()
    if not path.is_relative_to(batch):
        raise ValueError("store path escapes batch")
    if not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise ValueError(f"missing or invalid SHA-256: {relative}")
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
        raise ValueError(f"store SHA-256 mismatch: {relative}")
    return path


def read_adjusted_manifest(path: Path, target: date, symbols=None) -> dict:
    """Validate the archived batch and optionally project it onto a consumer cohort.

    Symbols are the six-digit codes used by the existing HPR contract. Exchange
    identity is checked against provider_symbol, and duplicate codes are rejected.
    Missing cohort members are omitted, never replaced by another price series.
    """
    path = Path(path).resolve()
    batch = path.parent
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("pipeline_version") != PIPELINE_VERSION:
        raise ValueError("unsupported adjusted store pipeline version")
    if manifest.get("as_of") != target.isoformat() or manifest.get("completed_through") != target.isoformat():
        raise ValueError("adjusted store target date mismatch")
    calendar = manifest.get("calendar") or {}
    if not calendar.get("version") or not calendar.get("authority"):
        raise ValueError("adjusted store calendar provenance missing")
    instruments = manifest.get("instruments")
    if not isinstance(instruments, list) or not instruments:
        raise ValueError("adjusted store instruments required")
    checked_calendars = set()
    seen = set()
    for item in instruments:
        code = item.get("symbol")
        exchange = item.get("exchange")
        suffix = {"SSE": "SH", "SZSE": "SZ"}.get(exchange)
        if (not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code)
                or suffix is None or item.get("provider_symbol") != f"{code}.{suffix}"
                or code in seen or item.get("currency") != "CNY"):
            raise ValueError("invalid or duplicate adjusted ETF identity")
        seen.add(code)
        if (item.get("series_mode") != "etf" or item.get("price_basis") != BASIS
                or item.get("adjustment_method") != METHOD
                or item.get("source") != "longbridge"
                or item.get("source_adjustment") != "ForwardAdjust"
                or not item.get("source_endpoint")):
            raise ValueError(f"{code}: incompatible adjusted store price basis or source")
        if item.get("calendar_end") != target.isoformat():
            raise ValueError(f"{code}: adjusted store calendar end mismatch")
        calendar_path = item.get("calendar_csv")
        if calendar_path != "sessions.csv":
            raise ValueError(f"{code}: unsupported adjusted store calendar path")
        if calendar_path not in checked_calendars:
            _checked_file(batch, calendar_path, calendar.get("csv_sha256"))
            checked_calendars.add(calendar_path)
        _checked_file(batch, item.get("prices_csv"), item.get("prices_sha256"))
    selected = instruments if symbols is None else [
        item for item in instruments if item["symbol"] in symbols
    ]
    return {**manifest, "instruments": selected}


def read_adjusted_closes(path: Path, target: date, symbol: str) -> tuple[tuple[date, Decimal], ...]:
    """Return one verified, sorted close-only series; no filling or rescaling.

    A caller may use this for trend, channel and risk research. It must separately
    check the required observation window and point-in-time/corporate-action
    limitations in the manifest. This series is not an execution-price series.
    """
    manifest = read_adjusted_manifest(path, target, {symbol})
    if not manifest["instruments"]:
        raise KeyError(f"{symbol}: no adjusted series in dated batch")
    spec = manifest["instruments"][0]
    batch = Path(path).resolve().parent
    prices = _checked_file(batch, spec["prices_csv"], spec["prices_sha256"])
    result = []
    with prices.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        required = {"trade_date", "close", "series_price_basis", "adjustment_method"}
        if not required.issubset(rows.fieldnames or []):
            raise ValueError("adjusted store CSV schema mismatch")
        for row in rows:
            day = _day(row["trade_date"])
            try:
                close = Decimal(row["close"])
            except (InvalidOperation, TypeError) as exc:
                raise ValueError("invalid adjusted close") from exc
            if (day > target or (result and day <= result[-1][0])
                    or not close.is_finite() or close <= 0
                    or row["series_price_basis"] != BASIS or row["adjustment_method"] != METHOD):
                raise ValueError(f"{symbol}: invalid adjusted close on {day}")
            result.append((day, close))
    if not result or result[-1][0] != target:
        raise ValueError(f"{symbol}: target close missing")
    return tuple(result)
