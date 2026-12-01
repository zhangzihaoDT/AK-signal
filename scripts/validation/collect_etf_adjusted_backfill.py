"""Prepare and run a bounded, resumable ETF exchange-roster shadow backfill."""
import argparse
from datetime import date
import json
from pathlib import Path
import re

from src.market_facts.etf_adjusted_backfill import freeze_backfill, validate_backfill
from src.market_facts.etf_adjusted_collect import SDKSource, collect, write_json

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    prepare = sub.add_parser("prepare")
    prepare.add_argument("--target", required=True, type=date.fromisoformat)
    prepare.add_argument("--roster-manifest", required=True, type=Path)
    prepare.add_argument("--listing-evidence", type=Path)
    prepare.add_argument("--plan", required=True, type=Path)
    run = sub.add_parser("collect")
    run.add_argument("--plan", required=True, type=Path)
    run.add_argument("--run-id", required=True)
    run.add_argument("--max-requests", required=True, type=int,
                     help="SDK budget for this invocation; use 0 to assemble verified archives offline")
    run.add_argument("--reuse-from", type=Path, action="append", default=[])
    run.add_argument("--interval", type=float, default=1.0)
    args = parser.parse_args()
    if args.action == "prepare":
        plan = freeze_backfill(args.target, args.roster_manifest, args.listing_evidence)
        args.plan.parent.mkdir(parents=True, exist_ok=True)
        if args.plan.exists() and json.loads(args.plan.read_text()) != plan:
            parser.error("plan already exists with different inputs")
        write_json(args.plan, plan)
        _, eligible, blocked = validate_backfill(plan)
        print(json.dumps({"eligible": len(eligible), "listing_evidence_missing": len(blocked)}))
        return 0

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", args.run_id):
        parser.error("invalid run ID")
    plan = json.loads(args.plan.read_text())
    target, _, _ = validate_backfill(plan)
    batch = ROOT / "data/sources/etf_adjusted/v1.1/backfill" / target.strftime("%Y%m%d") / args.run_id
    report = collect(batch, plan, ROOT / "config/market_calendars/XSHG.json", SDKSource(ROOT),
                     max_requests=args.max_requests, interval=args.interval, allow_incomplete=True,
                     reuse_batches=args.reuse_from)
    print(json.dumps({key: report[key] for key in ("status", "planned_slots", "evidenced_symbols",
                                                   "available_symbols", "run")}))
    return 0 if report["status"] == "COMPLETE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
