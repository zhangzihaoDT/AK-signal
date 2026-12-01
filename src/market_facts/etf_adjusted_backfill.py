"""Freeze an exchange-roster backfill while explicitly retaining identity gaps."""
import csv
from datetime import date
import json
from pathlib import Path
import re

from .etf_adjusted_plan import sha, window_start

SCOPE = "exchange_roster_backfill"
EXCHANGES = {"SSE": "SH", "SZSE": "SZ"}
MISSING_LISTING = "LISTING_DATE_UNVERIFIED"


def freeze_backfill(target, roster_manifest, listing_evidence=None):
    roster_manifest = Path(roster_manifest)
    definition = json.loads(roster_manifest.read_text())
    roster = roster_manifest.with_name("roster.csv")
    roster_hash = sha(roster)
    if roster_hash != definition["sha256"]["roster.csv"]:
        raise ValueError("exchange roster SHA-256 mismatch")
    snapshot = date.fromisoformat(definition["snapshot_date"])
    if snapshot > target:
        raise ValueError("exchange roster snapshot is newer than target")
    sources = {"roster_sha256": roster_hash, "roster_manifest_sha256": sha(roster_manifest)}
    evidence = {}
    if listing_evidence is not None:
        evidence_path = Path(listing_evidence)
        sources["listing_evidence_sha256"] = sha(evidence_path)
        with evidence_path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                symbol = row["provider_symbol"]
                if symbol in evidence or row["identity_verified"] != "true":
                    raise ValueError("duplicate or unverified supplemental listing evidence")
                evidence[symbol] = row
    records = []
    with roster.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            exchange = row["exchange"]
            symbol = f'{row["fund_code"]}.{EXCHANGES[exchange]}'
            supplement = evidence.pop(symbol, None)
            listing = row["listing_date"] or (supplement or {}).get("listing_date", "")
            url = (definition["sources"][exchange] if row["listing_date"]
                   else (supplement or {}).get("listing_evidence", ""))
            if supplement and supplement["listing_date"] != listing:
                raise ValueError(f"{symbol}: supplemental listing conflicts with roster")
            records.append({"provider_symbol": symbol, "listing_date": listing,
                            "listing_evidence": url})
    if evidence or len(records) != definition["total"]:
        raise ValueError("roster count or supplemental identity mismatch")
    plan = {"scope": SCOPE, "target": target.isoformat(), "roster_date": snapshot.isoformat(),
            "window_start": window_start(target).isoformat(), "sources": sources,
            "records": sorted(records, key=lambda row: row["provider_symbol"])}
    validate_backfill(plan)
    return plan


def validate_backfill(plan):
    target = date.fromisoformat(plan["target"])
    snapshot = date.fromisoformat(plan["roster_date"])
    if (plan["scope"] != SCOPE or snapshot > target
            or plan["window_start"] != window_start(target).isoformat()):
        raise ValueError("incompatible exchange roster plan")
    instruments, blocked = [], []
    seen = set()
    for row in plan["records"]:
        symbol = row["provider_symbol"]
        if not re.fullmatch(r"[0-9]{6}\.(SH|SZ)", symbol) or symbol[:6] in seen:
            raise ValueError("invalid or duplicate exchange roster identity")
        seen.add(symbol[:6])
        listing = row["listing_date"]
        if not listing:
            blocked.append({"provider_symbol": symbol, "status": MISSING_LISTING})
            continue
        parsed = date.fromisoformat(listing)
        if (parsed.isoformat() != listing or parsed > snapshot
                or not row["listing_evidence"].startswith("https://")):
            raise ValueError(f"{symbol}: invalid listing evidence")
        instruments.append({**row, "identity_verified": True, "primary_stratum": SCOPE,
                            "event_date": "", "stratum_evidence": ""})
    if not instruments:
        raise ValueError("exchange roster has no evidenced listings")
    return target, instruments, blocked
