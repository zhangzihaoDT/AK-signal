"""Prepare or collect an evidence-backed ETF adjusted-price shadow pilot."""
from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import re

from src.market_facts.etf_adjusted_collect import SDKSource, collect, write_json
from src.market_facts.etf_adjusted_plan import freeze_plan

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("prepare")
    prepare.add_argument("--target", type=date.fromisoformat, required=True)
    prepare.add_argument("--evidence", type=Path, required=True)
    prepare.add_argument("--baseline-manifest", type=Path)
    prepare.add_argument("--plan", type=Path, required=True)
    run = sub.add_parser("collect")
    run.add_argument("--plan", type=Path, required=True)
    run.add_argument("--run-id", required=True)
    run.add_argument("--calendar", type=Path, default=ROOT / "config/market_calendars/XSHG.json")
    run.add_argument("--max-requests", type=int, default=80)
    run.add_argument("--interval", type=float, default=1.0)
    run.add_argument("--attempts", type=int, default=3)
    run.add_argument("--backoff", type=float, default=2.0)
    run.add_argument("--failure-limit", type=int, default=3)
    run.add_argument("--allow-incomplete-plan", action="store_true")
    args = parser.parse_args()
    if args.command == "prepare":
        plan = freeze_plan(args.target, args.evidence, args.baseline_manifest)
        args.plan.parent.mkdir(parents=True, exist_ok=True)
        if args.plan.exists() and json.loads(args.plan.read_text()) != plan:
            parser.error("plan already exists with different evidence; use a new file")
        write_json(args.plan, plan)
        print(json.dumps({"complete": plan["complete"], "evidenced_symbols": len(plan["instruments"]),
                          "missing_slots": plan["missing_slots"]}, ensure_ascii=False))
        return 0 if plan["complete"] else 2
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", args.run_id):
        parser.error("invalid run ID")
    plan = json.loads(args.plan.read_text())
    target = date.fromisoformat(plan["target"])
    batch = ROOT / "data/sources/etf_adjusted/v1.1/pilot" / target.strftime("%Y%m%d") / args.run_id
    report = collect(batch, plan, args.calendar, SDKSource(ROOT),
                     max_requests=args.max_requests, interval=args.interval, attempts=args.attempts,
                     backoff=args.backoff, failure_limit=args.failure_limit,
                     allow_incomplete=args.allow_incomplete_plan)
    print(json.dumps({"status": report["status"], "candidate_only": True,
                      "evidenced_symbols": report["evidenced_symbols"],
                      "available_symbols": report["available_symbols"],
                      "report": str(batch / "collection_report.json")}, ensure_ascii=False))
    return 0 if report["status"] == "COMPLETE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
