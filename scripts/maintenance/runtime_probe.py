"""Read-only preflight executed by the candidate interpreter, never a scheduler."""

import argparse
from importlib.metadata import distributions
import json
import platform
import sys

from src.common.watchlist_runtime import PATHS
from src.market_facts.calendar import SessionCalendar
from src.research import etf_watchlist_daily as daily
from src.research import etf_watchlist_archive as archive
from src.research import etf_watchlist_scheduler as scheduler
from scripts.exploration import etf_volume_watch as report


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
        python=platform.python_version(),
        packages=sorted((d.name, d.version) for d in distributions()),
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
            daily.WATCHLIST_ARCHIVE / "watchlist_manifest.json",
        ):
            if not path.is_file() or not path.resolve().is_relative_to(PATHS.delivery / "data"):
                raise ValueError(f"missing or unsafe input: {path}")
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
