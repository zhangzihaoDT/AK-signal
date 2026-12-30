"""Operate the shadow ``anchor_close/v1`` validation tree without publishing it.

The script only writes under ``<state>/anchor_close/`` and reads accepted Sina
anchors from ``<state>/versions/``.  It never changes ``latest`` or delivery.
"""
from __future__ import annotations

import argparse
import csv
from datetime import date
import json
import os
from pathlib import Path

from src.research import etf_watchlist_anchor as anchor

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE = ROOT / "data/sources/etf_adjusted/v1.1/watchlist_daily_750k"
COHORT = ROOT / "config/etf_volume_750k_lots_20261120.csv"
CALENDAR = ROOT / "config/market_calendars/XSHG.json"


def trading_calendar():
    from src.market_facts.calendar import SessionCalendar

    return SessionCalendar.load(CALENDAR)


def cohort_codes():
    with COHORT.open(encoding="utf-8-sig", newline="") as stream:
        codes = {str(row["fund_code"]).strip() for row in csv.DictReader(stream)}
    if not codes or any(not anchor.CODE.fullmatch(code) for code in codes):
        raise ValueError("invalid frozen ETF cohort")
    return codes


def accepted_release_for(state, trade_date):
    versions = Path(state) / "versions"
    for path in sorted(versions.glob(f"{str(trade_date).replace('-', '')}-*")):
        try:
            receipt = json.loads((path / "release.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (receipt.get("status") == "ACCEPTED"
                and str(receipt.get("trade_date")) == str(trade_date)
                and receipt.get("source_version") is not None):
            return path
    return None


def action_dates(state):
    dates = set()
    for path in sorted((Path(state) / "versions").glob("*/state.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for event in payload.get("events") or []:
            if event.get("effective_date"):
                dates.add(str(event["effective_date"]))
    return dates


def _record(args, batch, raw_bytes=None):
    state = Path(args.state)
    directory = anchor.record_shadow_batch(state, batch, raw_bytes=raw_bytes)
    release = accepted_release_for(state, args.date)
    result = {"batch": directory.as_posix(), "provider": batch["provider"],
              "complete": batch.get("complete"), "candidate_count": batch["row_count"]}
    if release is None:
        result["comparison"] = "NO_SINA_ANCHOR"
    else:
        sina = anchor.load_sina_anchor(release, args.date)
        comparison = anchor.compare_anchor_batch(batch, sina, expected_codes=cohort_codes())
        anchor.record_comparison(state, batch, comparison)
        result.update(comparison=comparison["status"], diff_count=comparison["diff_count"],
                      publish_blocked=comparison["publish_blocked"],
                      differences=comparison["differences"][:20])
    paths = anchor.write_validation_report(
        state, action_dates=action_dates(state), calendar=trading_calendar(),
    )
    result.update(html=paths["html"].as_posix(), summary=paths["summary"].as_posix())
    return result


def _common(parser):
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--observed-at")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    raw = commands.add_parser("tushare-raw", help="parse a saved TuShare JSON response")
    _common(raw)
    raw.add_argument("--raw", type=Path, required=True)

    online = commands.add_parser("tushare-online", help="request one fund_daily page")
    _common(online)
    online.add_argument("--token-env", default="TUSHARE_TOKEN")

    tdx = commands.add_parser("tdx", help="read target-day rows from a local TDX package")
    _common(tdx)
    tdx.add_argument("--root", type=Path, required=True)
    tdx.add_argument("--price-scale", default="0.001")

    report = commands.add_parser("report", help="rebuild the shadow validation board")
    report.add_argument("--state", type=Path, default=DEFAULT_STATE)

    args = parser.parse_args()
    if args.command == "report":
        paths = anchor.write_validation_report(
            args.state, action_dates=action_dates(args.state), calendar=trading_calendar(),
        )
        print(json.dumps({key: path.as_posix() for key, path in paths.items()}))
        return
    if args.command == "tushare-online":
        token = os.environ.get(args.token_env)
        if not token:
            parser.error(f"environment variable {args.token_env} is empty")
        raw_bytes = anchor.fetch_tushare_fund_daily(args.date, token)
        batch = anchor.parse_tushare_fund_daily(
            raw_bytes, trade_date=args.date, expected_codes=cohort_codes(),
            observed_at=args.observed_at,
        )
    elif args.command == "tushare-raw":
        raw_bytes = args.raw.read_bytes()
        batch = anchor.parse_tushare_fund_daily(
            raw_bytes, trade_date=args.date, expected_codes=cohort_codes(),
            observed_at=args.observed_at,
        )
    else:
        from decimal import Decimal

        batch = anchor.load_tdx_anchor(
            args.root, trade_date=args.date, expected_codes=cohort_codes(),
            price_scale=Decimal(str(args.price_scale)), observed_at=args.observed_at,
        )
        raw_bytes = None
    print(json.dumps(_record(args, batch, raw_bytes), ensure_ascii=False))


if __name__ == "__main__":
    main()
