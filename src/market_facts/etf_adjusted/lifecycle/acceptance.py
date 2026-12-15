"""Isolated asset acceptance checks without publishing or research operators."""
from __future__ import annotations

import csv
from pathlib import Path


def _load_csv_rows(path: Path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def regression_against_latest(identity, candidate_dir: Path, prices_rel: str, target: str):
    latest_manifest = identity["latest_manifest"]
    item = next(
        (row for row in latest_manifest.get("instruments", [])
         if row.get("symbol") == identity["symbol"]),
        None,
    )
    if item is None:
        return {"status": "NOT_APPLICABLE", "reason": "symbol not in latest published asset"}
    latest_path = identity["asset_dir"] / item["prices_csv"]
    latest_rows = {
        row["trade_date"]: row for row in _load_csv_rows(latest_path)
        if row["trade_date"] <= target
    }
    new_rows = {row["trade_date"]: row for row in _load_csv_rows(candidate_dir / prices_rel)}
    mismatches = []
    for day, old in sorted(latest_rows.items()):
        new = new_rows.get(day)
        if new is None:
            mismatches.append({"date": day, "issue": "missing_in_candidate"})
            continue
        for field in ("close", "adjusted_close_unrounded", "raw_close",
                      "scale_exact", "offset_exact", "price_basis", "adjustment_method"):
            if new.get(field) != old.get(field):
                mismatches.append({
                    "date": day, "field": field,
                    "old": old.get(field), "new": new.get(field),
                })
    return {
        "status": "PASS" if not mismatches else "FAIL",
        "existing_tail_start": min(latest_rows) if latest_rows else None,
        "existing_tail_end": max(latest_rows) if latest_rows else None,
        "existing_tail_rows": len(latest_rows),
        "overlap_rows": sum(1 for day in latest_rows if day in new_rows),
        "matching_rows": len(latest_rows) - len({item["date"] for item in mismatches}),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:20],
        "new_full_rows": len(new_rows),
        "new_full_start": min(new_rows) if new_rows else None,
        "new_full_end": max(new_rows) if new_rows else None,
    }


_regression_against_latest = regression_against_latest

__all__ = ["regression_against_latest"]
