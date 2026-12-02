"""Compare business outputs of two accepted watchlist release paths."""
import argparse
import json
from pathlib import Path

from src.research.etf_watchlist_daily import digest_entries, fingerprint, store, validate_release


def compare(left, right):
    manifests = [store.read_json(path / "asset/manifest.json") for path in (left, right)]
    receipts = [validate_release(path) for path in (left, right)]
    if receipts[0]["trade_date"] != receipts[1]["trade_date"]:
        raise ValueError("release targets differ")
    stable_fields = ("symbol", "listing_date", "quality_status", "corporate_action_status",
                     "trade_days", "missing_trade_dates", "applied_actions", "metrics")
    instruments = [[{key: item.get(key) for key in stable_fields} for item in manifest["instruments"]]
                   for manifest in manifests]
    history = [store.read_json(path / "state.json") for path in (left, right)]
    same = {
        "raw_and_adjusted_price_csv": digest_entries(left / "asset/prices") == digest_entries(right / "asset/prices"),
        "events_and_revisions": (history[0]["events"], history[0].get("revisions", []))
                                == (history[1]["events"], history[1].get("revisions", [])),
        "coverage_and_applicable_events": instruments[0] == instruments[1],
        "verified_suspensions": history[0]["suspensions"] == history[1]["suspensions"],
    }
    for name in ("asset/sessions.csv", "metrics.csv", "hpr.json"):
        same[name] = fingerprint(left / name) == fingerprint(right / name)
    if not all(same.values()):
        raise ValueError(f"watchlist paths diverged: {[name for name, equal in same.items() if not equal]}")
    hpr = store.read_json(left / "hpr.json")
    return {
        "status": "PASS", "target": receipts[0]["trade_date"], "left": left.name, "right": right.name,
        "checks": same, "symbols": len(instruments[0]), "events": len(history[0]["events"]),
        "hpr_window_start": sorted({item["window_start"] for item in hpr["results"]}),
        "hpr_window_end": sorted({item["window_end"] for item in hpr["results"]}),
        "hpr_quality": hpr["summary"]["data_quality_counts"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("left", type=Path)
    parser.add_argument("right", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.left, args.right), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
