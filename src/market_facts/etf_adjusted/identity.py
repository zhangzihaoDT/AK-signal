"""ETF identity, listing evidence and published-asset discovery."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import re

from .io import ROOT

WATCHLIST_STATE = Path("data/sources/etf_adjusted/v1.1/watchlist_daily_750k")
ROSTER = Path("data/reference/etf_universe/20261127/roster.csv")
LISTING_EVIDENCE_FILES = (
    Path("data/audits/etf_adjusted_backfill/listing_evidence_sse_official.csv"),
    Path("data/audits/etf_adjusted_backfill/listing_evidence_yearbook.csv"),
)
AUDIT_ROOT = Path("data/audits/etf_risk_full_history")
CANDIDATE_ROOT = Path("data/sources/etf_adjusted/v1.1/full_history_candidates")


def normalize_code(code: str):
    if not isinstance(code, str):
        raise ValueError("ETF code must be a string")
    text = code.strip().upper()
    match = re.fullmatch(r"(\d{6})(?:\.(SH|SZ))?", text)
    if not match:
        raise ValueError("ETF code must be six digits, optionally .SH or .SZ")
    return match.group(1), match.group(2)


def latest_asset_dir(root: Path = ROOT) -> Path:
    root = Path(root).resolve()
    pointer = root / WATCHLIST_STATE / "latest"
    if not pointer.is_symlink():
        raise ValueError("latest watchlist adjusted asset pointer missing")
    version = pointer.resolve()
    versions = (root / WATCHLIST_STATE / "versions").resolve()
    if version.parent != versions or not version.is_dir():
        raise ValueError("latest watchlist adjusted asset pointer escapes versions")
    asset = version / "asset"
    if not (asset / "manifest.json").is_file():
        raise ValueError("latest watchlist adjusted asset manifest missing")
    return asset


_latest_asset_dir = latest_asset_dir


def _identity_from_latest(root: Path, code: str, suffix):
    asset_dir = latest_asset_dir(root)
    manifest = json.loads((asset_dir / "manifest.json").read_text(encoding="utf-8"))
    for item in manifest.get("instruments", []):
        if item.get("symbol") == code:
            if suffix and item.get("provider_symbol") != f"{code}.{suffix}":
                raise ValueError("ETF code suffix does not match latest asset identity")
            return {
                "symbol": code,
                "provider_symbol": item["provider_symbol"],
                "exchange": item["exchange"],
                "name": item["name"],
                "listing_date": item["listing_date"],
                "listing_evidence": (
                    f"{WATCHLIST_STATE.as_posix()}/latest/asset/manifest.json"
                ),
                "listing_evidence_type": "latest_watchlist_manifest",
                "target": manifest["as_of"],
                "asset_dir": asset_dir,
                "latest_manifest": manifest,
            }
    return None


def _identity_from_roster(root: Path, code: str, suffix):
    roster_path = root / ROSTER
    if not roster_path.is_file():
        return None
    with roster_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    row = next((item for item in rows if item.get("fund_code") == code), None)
    if row is None:
        return None
    exchange_code = "SH" if row.get("exchange") == "SSE" else "SZ"
    if suffix and suffix != exchange_code:
        raise ValueError("ETF code suffix does not match roster exchange")
    provider_symbol = f"{code}.{exchange_code}"
    listing_evidence = None
    listing_date = (row.get("listing_date") or "").strip() or None
    for relative in LISTING_EVIDENCE_FILES:
        path = root / relative
        if not path.is_file():
            continue
        with path.open(encoding="utf-8-sig", newline="") as stream:
            evidence_rows = list(csv.DictReader(stream))
        match = next(
            (item for item in evidence_rows if item.get("provider_symbol") == provider_symbol),
            None,
        )
        if match:
            listing_date = match.get("listing_date") or listing_date
            listing_evidence = match.get("listing_evidence") or listing_evidence
            break
    if not listing_date:
        raise ValueError(
            f"{provider_symbol}: verified listing date unavailable in local identity evidence"
        )
    if not listing_evidence:
        listing_evidence = (
            "https://fund.szse.cn/marketdata/fundslist/index.html"
            if row.get("exchange") == "SZSE"
            else f"{ROSTER.as_posix()}"
        )
    if not listing_evidence.startswith("https://"):
        listing_evidence = (root / listing_evidence).as_posix()
    asset_dir = latest_asset_dir(root)
    manifest = json.loads((asset_dir / "manifest.json").read_text(encoding="utf-8"))
    return {
        "symbol": code,
        "provider_symbol": provider_symbol,
        "exchange": row["exchange"],
        "name": row.get("fund_name") or code,
        "listing_date": listing_date,
        "listing_evidence": listing_evidence,
        "listing_evidence_type": "roster_or_listing_evidence",
        "target": manifest["as_of"],
        "asset_dir": asset_dir,
        "latest_manifest": manifest,
    }


def resolve_identity(code, root: Path = ROOT):
    normalized, suffix = normalize_code(code)
    root = Path(root).resolve()
    identity = _identity_from_latest(root, normalized, suffix)
    if identity is None:
        identity = _identity_from_roster(root, normalized, suffix)
    if identity is None:
        raise ValueError(f"ETF code not found in latest watchlist or local identity roster: {code}")
    return identity


__all__ = [
    "AUDIT_ROOT",
    "CANDIDATE_ROOT",
    "LISTING_EVIDENCE_FILES",
    "ROSTER",
    "WATCHLIST_STATE",
    "latest_asset_dir",
    "normalize_code",
    "resolve_identity",
]
