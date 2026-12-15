"""Command-line entry for ETF adjusted data asset lifecycle operations."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ..identity import normalize_code
from ..io import ROOT
from .backfill import run_backfill, scan_history_code
from .coverage import check_coverage, ensure_coverage


def _codes(values):
    codes = []
    for value in values or []:
        codes.extend(part.strip() for part in value.split(",") if part.strip())
    if not codes:
        raise ValueError("at least one --code is required")
    for code in codes:
        normalize_code(code)
    return codes


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="ETF adjusted data asset lifecycle: produce, scan and cover"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="run isolated full-history backfill and acceptance")
    run.add_argument("--code", required=True)
    run.add_argument("--target")
    run.add_argument("--root", type=Path, default=ROOT)
    run.add_argument("--archive-dir", type=Path)
    run.add_argument("--candidate-dir", type=Path)
    run.add_argument("--offline", action="store_true")
    run.add_argument("--interval", type=float, default=0.1)
    run.add_argument("--annual-report", action="append", default=[],
                     help="override YEAR=https://URL")

    scan = subparsers.add_parser("scan", help="scan raw/qfq adjustment differences")
    scan.add_argument("--code", required=True)
    scan.add_argument("--target")
    scan.add_argument("--root", type=Path, default=ROOT)
    scan.add_argument("--offline", action="store_true")
    scan.add_argument("--interval", type=float, default=0.1)

    check = subparsers.add_parser(
        "check-coverage", help="read-only check of public data coverage"
    )
    check.add_argument("--code", action="append", required=True)
    check.add_argument("--start")
    check.add_argument("--end")
    check.add_argument("--root", type=Path, default=ROOT)

    ensure = subparsers.add_parser(
        "ensure-coverage", help="explicit on-demand production for declared needs"
    )
    ensure.add_argument("--code", action="append", required=True)
    ensure.add_argument("--start")
    ensure.add_argument("--end")
    ensure.add_argument("--root", type=Path, default=ROOT)
    ensure.add_argument("--offline", action="store_true")
    ensure.add_argument("--interval", type=float, default=0.1)
    ensure.add_argument("--plan", action="store_true",
                        help="only return the action plan; do not produce")
    ensure.add_argument("--annual-report", action="append", default=[])

    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            receipt = run_backfill(
                args.code,
                target=args.target,
                root=args.root,
                archive_dir=args.archive_dir,
                candidate_dir=args.candidate_dir,
                offline=args.offline,
                interval=args.interval,
                annual_report_override_values=args.annual_report,
            )
            print(json.dumps({
                "status": receipt["status"],
                "symbol": receipt["symbol"],
                "price_rows": receipt["price_rows"],
                "first_trade_date": receipt["first_trade_date"],
                "last_trade_date": receipt["last_trade_date"],
                "corporate_action_history_coverage": receipt["corporate_action_history_coverage"],
                "full_history_status": receipt["full_history_status"],
                "candidate": receipt["candidate"],
                "audit_directory": receipt["audit_directory"],
            }, ensure_ascii=False, indent=2))
        elif args.command == "scan":
            result = scan_history_code(
                args.code, target=args.target, root=args.root,
                offline=args.offline, interval=args.interval,
            )
            print(json.dumps({
                "symbol": result["symbol"],
                "classification": result["classification"],
                "close_differences": result["scan"]["close_differences"],
                "difference_intervals": result["scan"]["difference_intervals"],
            }, ensure_ascii=False, indent=2))
        elif args.command == "check-coverage":
            result = check_coverage(
                _codes(args.code), start=args.start, end=args.end, root=args.root,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            result = ensure_coverage(
                _codes(args.code), start=args.start, end=args.end, root=args.root,
                offline=args.offline, interval=args.interval,
                execute=not args.plan,
                annual_report_override_values=args.annual_report,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        parser.exit(2, f"error: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
