"""Read-only preflight executed by the candidate interpreter, never a scheduler."""

import argparse
from datetime import datetime
import pandas as pd
import json
import warnings
import sys

from src.common.watchlist_runtime import PATHS, environment_identity
from src.market_facts.calendar import SessionCalendar
from src.research import etf_watchlist_daily as daily
from src.research import etf_watchlist_archive as archive
from src.research import etf_watchlist_scheduler as scheduler
from scripts.exploration import etf_volume_watch as report


def check_calendar(calendar, clock):
    today = clock.astimezone(daily.SHANGHAI).date()
    if not calendar.start <= today <= calendar.end:
        raise ValueError("XSHG outside coverage")
    if (calendar.end - today).days <= 30:
        warnings.warn(f"XSHG coverage ends {calendar.end}", stacklevel=2)


def check_anchors():
    records, _ = daily.base_evidence()
    if {row["code"] for row in records} != daily.cohort_codes():
        raise ValueError("archive cohort mismatch")
    archive.check_events()
    metrics = [
        "代码",
        "现价",
        "2年赔率",
        *(f"MA{n}" for n in report.WINDOWS),
        *(f"偏离MA{n}" for n in report.WINDOWS if n > 1),
    ]
    for path, fields in (
        (daily.BASE_AUDIT / "metrics.csv", metrics),
        (report.FAF_SNAPSHOT, ["symbol", "exchange", "name_cn", "metadata_source"]),
        (archive.V10 / "sessions.csv", ["trade_date"]),
    ):
        frame = pd.read_csv(path, usecols=fields, dtype=str)
        if frame.empty or frame[fields[0]].isna().any() or frame[fields[0]].duplicated().any():
            raise ValueError(f"invalid anchor: {path}")
        if fields[0] == "trade_date":
            pd.to_datetime(frame["trade_date"], format="%Y-%m-%d", errors="raise")
    bars = pd.read_parquet(
        daily.BASE_AUDIT / "sina_daily.parquet",
        columns=[
            "date",
            "close",
            "fund_code",
            "price_provider",
            "price_endpoint",
            "series_price_basis",
        ],
    )
    if bars.empty:
        raise ValueError("empty Sina archive")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--assets", action="store_true")
    args = parser.parse_args()
    if not PATHS.runtime or sys.version_info[:3] != (3, 13, 5):
        raise ValueError("wrong runtime interpreter")
    if scheduler.PATHS != PATHS or daily.ROOT != PATHS.code or report.ROOT != PATHS.code:
        raise ValueError("mixed deployment roots")
    calendar = SessionCalendar.load(daily.CALENDAR)
    if calendar.exchange != "XSHG" or not daily.cohort_codes():
        raise ValueError("invalid calendar or cohort")
    for path in (
        report.FAF / "scripts/classify.py",
        report.FAF_EVIDENCE,
        report.NAME_REFERENCE,
        report.FAF_AUDIT_REVIEW,
        PATHS.code / "scripts/validation/pdf_text.swift",
    ):
        if not path.is_file():
            raise ValueError(f"missing code input: {path}")
    result = dict(
        **environment_identity(),
        calendar_sha256=calendar.digest,
    )
    if args.assets:
        for path in (
            report.FAF_SNAPSHOT,
            daily.BASE_MANIFEST,
            daily.BASE_AUDIT / "metrics.csv",
            daily.BASE_AUDIT / "sina_daily.parquet",
            archive.V01 / "events.json",
            archive.V10 / "sessions.csv",
            daily.WATCHLIST_ARCHIVE / "archive_contract.json",
            daily.WATCHLIST_ARCHIVE / "watchlist_manifest.json",
        ):
            if not path.is_file() or not path.resolve().is_relative_to(PATHS.delivery / "data"):
                raise ValueError(f"missing or unsafe input: {path}")
        check_calendar(calendar, datetime.now(daily.SHANGHAI))
        check_anchors()
        directory = daily.release_path(PATHS.state)
        if not directory or not directory.is_relative_to(PATHS.state):
            raise ValueError("missing or unsafe latest")
        daily.validate_release(directory)
        if daily.release_path(PATHS.state) != directory:
            raise ValueError("latest changed during preflight")
        result["asset_version"] = directory.name
    print(json.dumps(result))


if __name__ == "__main__":
    main()
