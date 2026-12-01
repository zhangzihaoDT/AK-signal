"""Read-only ETF adjusted close store, backed by the V1.0 archived batch.

This module performs no collection, price adjustment, publishing or strategy work.
The manifest is a local integrity contract, not independent source certification.
"""
from __future__ import annotations

import csv
import hashlib
import json
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
import re


BASIS = "adjusted_etf_close"
METHOD = "qfq"
PIPELINE_VERSION = "1.0"
WATCHLIST_PIPELINE_VERSION = "1.1"
WATCHLIST_COLLECTION_VERSION = "p3.3a-watchlist-1.1"
WATCHLIST_DATASET = "etf_watchlist_adjusted_price"
WATCHLIST_ACCEPTED_QUALITY = {
    "ACCEPTED", "ACCEPTED_OFFICIAL_SUSPENSION", "LISTING_LIMITED",
}


def _day(value):
    result = date.fromisoformat(value)
    if result.isoformat() != value:
        raise ValueError("date must be ISO YYYY-MM-DD")
    return result


def adjusted_manifest_path(root: Path, target: date) -> Path:
    """Resolve an exact dated batch; never use a latest or prior-date fallback."""
    return Path(root) / "data/sources/etf_adjusted/v1.0" / target.strftime("%Y%m%d") / "manifest.json"


def watchlist_adjusted_manifest_path(root: Path, target: date) -> Path:
    """Resolve the exact P3.3-A watchlist candidate for a trade date."""
    return (
        Path(root) / "data/sources/etf_adjusted/v1.1/watchlist"
        / target.strftime("%Y%m%d") / "p33a-watchlist-02" / "manifest.json"
    )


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


def read_watchlist_adjusted_manifest(path: Path, target: date, symbols=None) -> dict:
    """Validate the P3.3-A research candidate without promoting it to V1.0.

    The candidate is a close-only, explicitly anchored shadow asset. All
    requested symbols must be present and each file must match its recorded
    digest. No fallback to a different source or adjustment basis is allowed.
    """
    path = Path(path).resolve()
    batch = path.parent
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if (manifest.get("pipeline_version") != WATCHLIST_PIPELINE_VERSION
            or manifest.get("collection_version") != WATCHLIST_COLLECTION_VERSION
            or manifest.get("dataset") != WATCHLIST_DATASET):
        raise ValueError("unsupported watchlist adjusted candidate")
    if (manifest.get("as_of") != target.isoformat()
            or manifest.get("completed_through") != target.isoformat()):
        raise ValueError("watchlist adjusted candidate target mismatch")
    if (manifest.get("quality") or {}).get("status") != "WATCHLIST_ACCEPTED_WITH_DECLARED_LIMITATIONS":
        raise ValueError("watchlist batch quality is not accepted")
    evidence = manifest.get("evidence_audit") or {}
    evidence_path = _checked_file(batch, evidence.get("file"), evidence.get("sha256"))
    audit = json.loads(evidence_path.read_text(encoding="utf-8"))
    store = manifest.get("corporate_action_store") or {}
    if (audit.get("status") != "CORPORATE_ACTION_EVIDENCE_VERIFIED"
            or audit.get("target") != target.isoformat()
            or any(not audit.get(key) or audit[key] != store.get(key)
                   for key in ("events_sha256", "coverage_sha256"))):
        raise ValueError("watchlist corporate action evidence receipt mismatch")
    engine = manifest.get("adjustment_engine") or {}
    if (engine.get("anchor_date") != target.isoformat()
            or engine.get("quote_tick") != "0.001"
            or engine.get("rounding") != "ROUND_HALF_UP"):
        raise ValueError("watchlist adjustment anchor or quote contract mismatch")
    calendar = manifest.get("calendar") or {}
    if (calendar.get("csv") != "sessions.csv"
            or calendar.get("end") != target.isoformat()):
        raise ValueError("watchlist candidate calendar contract mismatch")
    _checked_file(batch, calendar.get("csv"), calendar.get("csv_sha256"))
    instruments = manifest.get("instruments")
    if not isinstance(instruments, list) or not instruments:
        raise ValueError("watchlist candidate instruments required")
    seen = set()
    for item in instruments:
        code = item.get("symbol")
        exchange = item.get("exchange")
        suffix = {"SSE": "SH", "SZSE": "SZ"}.get(exchange)
        quality = item.get("quality_status")
        if (not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code)
                or suffix is None or item.get("provider_symbol") != f"{code}.{suffix}"
                or code in seen or item.get("currency") != "CNY"):
            raise ValueError("invalid or duplicate watchlist candidate identity")
        seen.add(code)
        if (item.get("series_mode") != "etf"
                or item.get("price_basis") != BASIS
                or item.get("adjustment_method") != METHOD
                or item.get("source") != "tencent_raw_day+aksignal_affine_engine"
                or not item.get("source_endpoint")
                or item.get("target_date") != target.isoformat()
                or item.get("anchor_date") != target.isoformat()
                or item.get("point_in_time_verified") is not False
                or item.get("validation_scope") != "close_only"):
            raise ValueError(f"{code}: incompatible watchlist candidate price basis")
        if quality not in WATCHLIST_ACCEPTED_QUALITY:
            raise ValueError(f"{code}: watchlist candidate quality is not accepted: {quality}")
        if item.get("corporate_action_history_complete") is not True:
            raise ValueError(f"{code}: corporate-action evidence is incomplete")
        if item.get("source_window_end") != target.isoformat():
            raise ValueError(f"{code}: candidate price window does not reach target")
        if item.get("raw_capture", {}).get("field") != "day":
            raise ValueError(f"{code}: candidate raw source field is not day")
        if item.get("prices_csv") is None:
            raise ValueError(f"{code}: candidate price file missing")
        _checked_file(batch, item.get("prices_csv"), item.get("prices_sha256"))
    selected = instruments if symbols is None else [
        item for item in instruments if item["symbol"] in symbols
    ]
    if symbols is not None:
        missing = set(symbols) - {item["symbol"] for item in selected}
        if missing:
            raise ValueError(
                "watchlist candidate missing requested instruments: "
                + ", ".join(sorted(missing))
            )
    return {**manifest, "instruments": selected}


def _read_watchlist_instrument(batch: Path, spec: dict, target: date,
                               calendar_days: list[date]) -> dict:
    prices_path = _checked_file(batch, spec["prices_csv"], spec["prices_sha256"])
    calendar_set = set(calendar_days)
    listing_date = _day(spec["listing_date"])
    source_start = _day(spec["source_window_start"])
    source_end = _day(spec["source_window_end"])
    if source_end != target or source_start > target or listing_date > target:
        raise ValueError(f"{spec['symbol']}: invalid listing or source window")

    result = []
    with prices_path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {
            "trade_date", "close", "adjusted_close_unrounded", "raw_close",
            "price_basis", "adjustment_method",
        }
        if not required.issubset(reader.fieldnames or []):
            raise ValueError("watchlist adjusted price CSV schema mismatch")
        for row in reader:
            day = _day(row["trade_date"])
            try:
                close = Decimal(row["close"])
                unrounded = Decimal(row["adjusted_close_unrounded"])
                raw_close = Decimal(row["raw_close"])
            except (InvalidOperation, TypeError) as exc:
                raise ValueError("invalid watchlist adjusted close") from exc
            if (day > target or day < listing_date or day < source_start
                    or day > source_end or day not in calendar_set
                    or (result and day <= result[-1]["trade_date"])
                    or any(not value.is_finite() or value <= 0
                           for value in (close, unrounded, raw_close))
                    or row["price_basis"] != BASIS
                    or row["adjustment_method"] != METHOD
                    or close != unrounded.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)):
                raise ValueError(f"{spec['symbol']}: invalid adjusted close on {day}")
            result.append({
                "trade_date": day,
                "close": close,
                "adjusted_close_unrounded": unrounded,
                "raw_close": raw_close,
            })
    if not result or result[-1]["trade_date"] != target:
        raise ValueError(f"{spec['symbol']}: target close missing")
    if (len(result) != spec.get("trade_days")
            or result[0]["trade_date"].isoformat() != spec.get("first_trade_date")
            or result[-1]["trade_date"].isoformat() != spec.get("last_trade_date")):
        raise ValueError(f"{spec['symbol']}: candidate price row coverage mismatch")
    if result[-1]["close"] != result[-1]["raw_close"]:
        raise ValueError(
            f"{spec['symbol']}: adjusted anchor differs from raw target close"
        )
    return {
        "symbol": spec["symbol"],
        "target_date": target,
        "anchor_date": spec["anchor_date"],
        "price_basis": spec["price_basis"],
        "adjustment_method": spec["adjustment_method"],
        "source": spec["source"],
        "source_endpoint": spec["source_endpoint"],
        "quality_status": spec["quality_status"],
        "corporate_action_status": spec["corporate_action_status"],
        "corporate_action_history_complete": spec["corporate_action_history_complete"],
        "listing_date": spec["listing_date"],
        "listing_date_verified": spec["listing_date_verified"],
        "source_window_start": spec["source_window_start"],
        "source_window_end": spec["source_window_end"],
        "candidate_metrics": spec.get("metrics", {}),
        "prices_csv": spec["prices_csv"],
        "prices_sha256": spec["prices_sha256"],
        "corporate_actions": spec.get("applied_actions", []),
        "reasons": spec.get("reasons", []),
        "prices": tuple(result),
        "calendar": tuple(calendar_days),
    }


def read_watchlist_adjusted_batch(path: Path, target: date, symbols=None) -> tuple[dict, dict]:
    """Read and verify a requested watchlist subset once from the candidate."""
    manifest_path = Path(path).resolve()
    manifest = read_watchlist_adjusted_manifest(manifest_path, target, symbols)
    batch = manifest_path.parent
    calendar_path = _checked_file(
        batch, manifest["calendar"]["csv"], manifest["calendar"]["csv_sha256"]
    )
    with calendar_path.open(encoding="utf-8-sig", newline="") as stream:
        calendar_rows = list(csv.DictReader(stream))
    calendar_days = [_day(row["trade_date"]) for row in calendar_rows]
    if (not calendar_days or calendar_days[-1] != target
            or any(right <= left for left, right in zip(calendar_days, calendar_days[1:]))):
        raise ValueError("watchlist candidate calendar is invalid")
    series = {
        spec["symbol"]: _read_watchlist_instrument(
            batch, spec, target, calendar_days
        )
        for spec in manifest["instruments"]
    }
    manifest["manifest_sha256"] = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    return manifest, series


def read_watchlist_adjusted_series(path: Path, target: date, symbol: str) -> dict:
    """Read one verified P3.3-A close series plus its provenance and quality."""
    manifest, series = read_watchlist_adjusted_batch(path, target, {symbol})
    if symbol not in series:
        raise KeyError(f"{symbol}: watchlist adjusted series unavailable")
    value = series[symbol]
    value["manifest_sha256"] = manifest["manifest_sha256"]
    return value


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
