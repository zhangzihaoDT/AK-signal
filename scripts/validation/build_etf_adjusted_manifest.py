#!/usr/bin/env python3
"""Build HPR inputs from archived, explicitly forward-adjusted Longbridge responses."""
from __future__ import annotations

import argparse
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import tempfile
from zoneinfo import ZoneInfo

from src.market_facts.calendar import SessionCalendar

ENDPOINT = "history_candlesticks_by_date"
BASIS = "adjusted_etf_close"
METHOD = "qfq"
SHANGHAI = ZoneInfo("Asia/Shanghai")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def atomic_write(path, write):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="",
                                     dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            write(stream)
            stream.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def write_csv(path, rows):
    atomic_write(path, lambda stream: csv.writer(stream).writerows(rows))


def read_segment(batch, query, symbol, calendar, listing, target):
    request = query["request"]
    start = date.fromisoformat(request["start"])
    end = date.fromisoformat(request["end"])
    if not (request["symbol"] == symbol and request["forward_adjust"] is True
            and request["period"] == "day" and request["trade_sessions"] == "intraday"
            and start <= end <= target):
        raise ValueError(f"{symbol}: invalid forward-adjusted request")
    path = batch / query["response"]
    if digest(path) != query["sha256"]:
        raise ValueError(f"{path}: response hash mismatch")
    saved_at = datetime.fromisoformat(query["saved_at"])
    if saved_at.tzinfo is None or saved_at < datetime.fromisoformat(calendar.closes[target.isoformat()]):
        raise ValueError(f"{path}: response saved before the target session closed")
    response = json.loads(path.read_bytes())
    if response.get("isError") or len(response["content"]) != 1:
        raise ValueError(f"{path}: unsuccessful or ambiguous response")
    # Truncated connector responses include a warning prefix and fail JSON parsing.
    bars = json.loads(response["content"][0]["text"])
    if not isinstance(bars, list):
        raise ValueError(f"{path}: expected full bar array")
    rows = {}
    sessions = set(calendar.days)
    for bar in bars:
        timestamp = datetime.fromisoformat(bar["timestamp"])
        trade_date = timestamp.astimezone(SHANGHAI).date()
        if (timestamp.tzinfo is None or bar["trade_session"] != "Intraday"
                or not max(start, listing) <= trade_date <= end or trade_date not in sessions
                or trade_date in rows):
            raise ValueError(f"{path}: invalid or repeated session {trade_date}")
        close = Decimal(bar["close"])
        if not close.is_finite() or close <= 0:
            raise ValueError(f"{path}: invalid close on {trade_date}")
        rows[trade_date] = bar["close"]
    return start, end, rows


def build(batch, calendar_path):
    catalog_path = batch / "capture.json"
    catalog = json.loads(catalog_path.read_bytes())
    if catalog["source"] != "longbridge" or catalog["source_endpoint"] != ENDPOINT:
        raise ValueError("unsupported capture source")
    adapter = catalog.get("source_adapter", "longbridge_mcp")
    if adapter not in {"longbridge_mcp", "longbridge_sdk"}:
        raise ValueError("unsupported capture adapter")
    calendar = SessionCalendar.load(calendar_path)
    target = date.fromisoformat(catalog["as_of"])
    if target not in calendar.days:
        raise ValueError("target must be a trading session")
    identity_capture = catalog["identity_capture"]
    identity_path = batch / identity_capture["response"]
    if digest(identity_path) != identity_capture["sha256"]:
        raise ValueError("static identity response hash mismatch")
    identity_response = json.loads(identity_path.read_bytes())
    if identity_response.get("isError") or len(identity_response["content"]) != 1:
        raise ValueError("unsuccessful or ambiguous static identity response")
    identity_rows = json.loads(identity_response["content"][0]["text"])
    identities = {row["symbol"]: row for row in identity_rows}
    if len(identities) != len(identity_rows):
        raise ValueError("duplicate static identities")

    instruments = []
    outputs = {}
    seen = set()
    for item in catalog["instruments"]:
        symbol = item["provider_symbol"]
        code, market = symbol.split(".")
        if (len(code) != 6 or not code.isascii() or not code.isdigit()
                or market not in {"SH", "SZ"} or code in seen):
            raise ValueError(f"invalid or repeated ETF symbol {symbol}")
        seen.add(code)
        identity = identities[symbol]
        exchange = {"SH": "SSE", "SZ": "SZSE"}[market]
        if identity["exchange"] != exchange or identity["currency"] != "CNY":
            raise ValueError(f"{symbol}: static identity market or currency mismatch")
        listing = date.fromisoformat(item["listing_date"])
        if not item["listing_evidence"].startswith("https://") or listing > target:
            raise ValueError(f"{symbol}: listing evidence required")
        segments = sorted(
            (read_segment(batch, query, symbol, calendar, listing, target)
             for query in item["captures"]),
            key=lambda segment: segment[0],
        )
        if not segments:
            raise ValueError(f"{symbol}: no adjusted responses")
        rows = {}
        next_start = segments[0][0]
        for start, end, records in segments:
            if start != next_start:
                raise ValueError(f"{symbol}: request windows overlap or have a gap")
            rows.update(records)
            next_start = end + timedelta(days=1)
        source_start = segments[0][0]
        if target not in rows or not calendar.start <= source_start <= target <= calendar.end:
            raise ValueError(f"{symbol}: target close missing or calendar coverage insufficient")
        expected = {day for day in calendar.days if max(listing, source_start) <= day <= target}
        missing = sorted(expected - rows.keys())
        prices = f"{symbol}.{METHOD}.csv"
        outputs[prices] = [
            ("trade_date", "close", "series_price_basis", "adjustment_method"),
            *((day.isoformat(), rows[day], BASIS, METHOD) for day in sorted(rows)),
        ]
        instruments.append(dict(
            symbol=code, provider_symbol=symbol, exchange=exchange,
            name=identity["name_cn"], series_mode="etf", currency="CNY",
            source="longbridge", source_adapter=adapter, source_endpoint=ENDPOINT,
            price_basis=BASIS, price_basis_verified=False, adjustment_method=METHOD,
            source_adjustment="ForwardAdjust", point_in_time_verified=False,
            validation_scope="close_only", prices_csv=prices, calendar_csv="sessions.csv",
            calendar_start=calendar.start.isoformat(), calendar_end=target.isoformat(),
            listing_date=listing.isoformat(), listing_date_verified=True,
            listing_evidence=item["listing_evidence"], source_window_start=source_start.isoformat(),
            source_window_end=segments[-1][1].isoformat(),
            first_trade_date=min(rows).isoformat(), last_trade_date=max(rows).isoformat(),
            trade_days=len(rows), expected_trade_days=len(expected),
            missing_trade_dates=[day.isoformat() for day in missing],
            captures=item["captures"],
        ))
    if not instruments:
        raise ValueError("no instruments in capture index")
    for filename, rows in outputs.items():
        write_csv(batch / filename, rows)
    calendar_csv = batch / "sessions.csv"
    write_csv(calendar_csv, [("trade_date",), *((day.isoformat(),) for day in calendar.days if day <= target)])
    for instrument in instruments:
        instrument["prices_sha256"] = digest(batch / instrument["prices_csv"])
    manifest = dict(
        pipeline_version="1.0", as_of=target.isoformat(), completed_through=target.isoformat(),
        lookback_years=2, capture_index_sha256=digest(catalog_path), identity_capture=identity_capture,
        calendar=dict(version=calendar.version, authority=calendar.authority,
                      source_sha256=calendar.digest, csv_sha256=digest(calendar_csv)),
        instruments=instruments,
    )
    if catalog.get("collection_version"):
        manifest["collection_version"] = catalog["collection_version"]
        manifest["plan_sha256"] = catalog["plan_sha256"]
        manifest["identity_source_captures"] = catalog["identity_source_captures"]
    atomic_write(batch / "manifest.json",
                 lambda stream: json.dump(manifest, stream, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("--calendar", type=Path, default=Path("config/market_calendars/XSHG.json"))
    args = parser.parse_args()
    build(args.batch, args.calendar)
