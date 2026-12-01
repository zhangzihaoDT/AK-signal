"""Freeze an evidence-backed engineering cohort; never infer corporate actions from names."""
from __future__ import annotations

import calendar
from collections import Counter
import csv
from datetime import date
import hashlib
import json
from pathlib import Path
import re

from .etf_adjusted import read_adjusted_manifest

PLAN_VERSION = "1.1"
BASELINE = frozenset({"513290.SH", "159502.SZ", "159509.SZ", "517380.SH", "520700.SH"})
QUOTAS = {
    "baseline": 5, "recent_listing": 5, "dividend": 4, "split": 3,
    "suspension": 3, "domestic_equity": 2, "cross_border": 2,
    "bond": 2, "money": 2, "commodity": 2,
}
EVENTS = {"dividend", "split", "suspension"}
FIELDS = ("provider_symbol", "listing_date", "listing_evidence", "identity_verified",
          "primary_stratum", "stratum_evidence", "event_date")


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")


def window_start(target):
    year = target.year - 2
    return date(year, target.month, min(target.day, calendar.monthrange(year, target.month)[1]))


def _day(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("date must be ISO YYYY-MM-DD")
    return parsed


def _url(value):
    return isinstance(value, str) and value.startswith("https://") and len(value) > 8


def normalize(row, target):
    item = {key: row.get(key, "") for key in FIELDS}
    symbol, stratum = item["provider_symbol"], item["primary_stratum"]
    if (not isinstance(symbol, str) or not re.fullmatch(r"[0-9]{6}\.(SH|SZ)", symbol)
            or stratum not in QUOTAS or item["identity_verified"] not in (True, "true")
            or not _url(item["listing_evidence"])):
        raise ValueError("invalid or unverified cohort identity/stratum")
    listing = _day(item["listing_date"])
    if listing > target:
        raise ValueError(f"{symbol}: listing after target")
    if (stratum == "baseline") != (symbol in BASELINE):
        raise ValueError(f"{symbol}: baseline membership mismatch")
    if stratum == "recent_listing" and not window_start(target) < listing <= target:
        raise ValueError(f"{symbol}: not a recent listing in the two-year window")
    if stratum not in {"baseline", "recent_listing"} and not _url(item["stratum_evidence"]):
        raise ValueError(f"{symbol}: stratum evidence required")
    if stratum in EVENTS:
        event = _day(item["event_date"])
        if not max(window_start(target), listing) <= event <= target:
            raise ValueError(f"{symbol}: event outside effective window")
    elif item["event_date"]:
        raise ValueError(f"{symbol}: event_date only for event strata")
    item["identity_verified"] = True
    return item


def freeze_plan(target, evidence_csv, baseline_manifest=None):
    """Operator-reviewed evidence in, deterministic nonoverlapping cohort out.

    URLs and verification assertions are recorded, not independently certified
    by this offline selector. Input rows assign one primary stratum each.
    """
    evidence_csv = Path(evidence_csv)
    with evidence_csv.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not set(FIELDS).issubset(reader.fieldnames or []):
            raise ValueError("invalid cohort evidence CSV schema")
        items = list(reader)
    sources = {"evidence_csv_sha256": sha(evidence_csv)}
    if baseline_manifest is not None:
        baseline_manifest = Path(baseline_manifest)
        baseline_date = _day(json.loads(baseline_manifest.read_text())["as_of"])
        if baseline_date > target:
            raise ValueError("baseline archive is from the future")
        baseline = read_adjusted_manifest(baseline_manifest, baseline_date)
        sources["baseline_manifest_sha256"] = sha(baseline_manifest)
        for spec in baseline["instruments"]:
            if spec["provider_symbol"] in BASELINE and spec.get("listing_date_verified") is True:
                items.append({"provider_symbol": spec["provider_symbol"],
                              "listing_date": spec["listing_date"],
                              "listing_evidence": spec["listing_evidence"],
                              "identity_verified": True, "primary_stratum": "baseline"})
    normalized = [normalize(row, target) for row in items]
    codes = [row["provider_symbol"].split(".")[0] for row in normalized]
    if len(set(codes)) != len(codes):
        raise ValueError("duplicate cohort evidence identity")
    selected = []
    for stratum, quota in QUOTAS.items():
        rows = sorted((row for row in normalized if row["primary_stratum"] == stratum),
                      key=lambda row: row["provider_symbol"])
        selected.extend(rows[:quota])
    counts = Counter(row["primary_stratum"] for row in selected)
    missing = {key: quota - counts[key] for key, quota in QUOTAS.items()}
    return {"plan_version": PLAN_VERSION, "target": target.isoformat(),
            "window_start": window_start(target).isoformat(), "quotas": QUOTAS,
            "instruments": selected, "missing_slots": missing,
            "complete": not any(missing.values()), "sources": sources,
            "selection": "operator-reviewed evidence; one primary stratum per ETF; sorted code",
            "candidate_count": len(normalized)}


def validate_plan(plan):
    target = _day(plan["target"])
    if (plan["plan_version"] != PLAN_VERSION or plan["quotas"] != QUOTAS
            or plan["window_start"] != window_start(target).isoformat()):
        raise ValueError("incompatible cohort plan")
    items = [normalize(row, target) for row in plan["instruments"]]
    codes = [row["provider_symbol"].split(".")[0] for row in items]
    if len(set(codes)) != len(codes):
        raise ValueError("duplicate plan identity")
    counts = Counter(row["primary_stratum"] for row in items)
    missing = {key: quota - counts[key] for key, quota in QUOTAS.items()}
    if (any(n < 0 for n in missing.values()) or missing != plan["missing_slots"]
            or plan["complete"] is not (not any(missing.values()))):
        raise ValueError("invalid cohort quota accounting")
    if not items:
        raise ValueError("cohort plan has no evidenced instruments")
    return target, items
