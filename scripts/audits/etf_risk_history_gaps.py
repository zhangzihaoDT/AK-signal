"""Build a reproducible history-gap inventory for TRUNCATED ETFs in ETF Risk Profile.

Reads the latest accepted adjusted-price asset, identifies TRUNCATED ETFs via the
shared risk-profile operator, and compares their required pre-asset history with
local raw price data and local corporate-action evidence. This audit is read-only
for source assets; it only writes the requested gap-list artifacts.
"""
from __future__ import annotations

import argparse
import csv
from datetime import date, datetime
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.research.etf_risk_calculator import (  # noqa: E402
    WATCHLIST_STATE,
    calculate_etfs,
)

RAW_ROOT = Path("data/sources/etf_em_sina/raw")
WATCHLIST_ACTIONS = Path("data/audits/etf_watchlist_price_store/v1.0/20261127-750k/actions")
LEGACY_ACTION_STORE = Path("data/audits/etf_corporate_actions/v0.1/20261130")
OUTPUT_DIR = Path("data/audits/etf_risk_calculator")
REPORT_VERSION = "1.0"

CSV_FIELDS = [
    "code",
    "name",
    "provider_symbol",
    "exchange",
    "listing_date",
    "asset_history_start",
    "gap_end_date",
    "gap_calendar_days",
    "listing_before_local_calendar_start",
    "gap_expected_sessions_local_calendar",
    "local_raw_earliest_date",
    "local_raw_latest_date_before_gap",
    "local_raw_pre_gap_sessions",
    "local_raw_covered_expected_sessions",
    "local_raw_missing_expected_sessions",
    "local_raw_status",
    "watchlist_action_coverage_start",
    "legacy_action_coverage_start",
    "legacy_action_history_complete",
    "local_corporate_action_coverage_start",
    "pre_gap_action_evidence_status",
    "recorded_pre_gap_action_events",
    "blocking_reasons",
    "next_step",
]


def _day(value: str) -> date:
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError(f"invalid ISO date: {value!r}")
    return parsed


def _load_actions(root: Path):
    coverage_path = root / WATCHLIST_ACTIONS / "coverage.json"
    events_path = root / WATCHLIST_ACTIONS / "events.json"
    coverage = json.loads(coverage_path.read_text(encoding="utf-8"))
    events = json.loads(events_path.read_text(encoding="utf-8"))
    by_code = {item["code"]: item for item in coverage}
    event_counts = {}
    for event in events:
        code = str(event.get("symbol", "")).split(".")[0]
        if event.get("effective_date", "") < "2024-11-27":
            event_counts[code] = event_counts.get(code, 0) + 1
    legacy_path = root / LEGACY_ACTION_STORE / "coverage.json"
    legacy = {}
    if legacy_path.is_file():
        for item in json.loads(legacy_path.read_text(encoding="utf-8")):
            legacy[str(item.get("symbol", "")).split(".")[0]] = item
    return by_code, event_counts, legacy


def _load_raw_dates(root: Path, code: str) -> set[date]:
    path = root / RAW_ROOT / f"{code}.parquet"
    if not path.is_file():
        return set()
    frame = pd.read_parquet(path, columns=["date"])
    return {timestamp.date() for timestamp in pd.to_datetime(frame["date"])}


def _action_coverage(item):
    if not item:
        return None
    return {
        "start": item.get("coverage_start"),
        "end": item.get("coverage_end"),
        "history_complete": item.get("history_complete") is True,
    }


def build_gap_rows(
    *,
    manifest: dict,
    truncated_results: list[dict],
    sessions: list[date],
    raw_dates_by_code: dict[str, set[date]],
    watchlist_actions_by_code: dict[str, dict],
    legacy_actions_by_code: dict[str, dict],
    pre_gap_event_counts: dict[str, int],
):
    """Build one gap row per TRUNCATED ETF from explicit local evidence."""
    items = {item["symbol"]: item for item in manifest["instruments"]}
    calendar_start = min(sessions)
    rows = []
    for result in sorted(truncated_results, key=lambda item: item["symbol"]):
        code = result["symbol"]
        item = items[code]
        listing = _day(item["listing_date"])
        asset_start = _day(item["source_window_start"])
        pre_asset_sessions = [session for session in sessions if session < asset_start]
        if not pre_asset_sessions:
            raise ValueError(f"no calendar session before asset history start: {code}")
        gap_end = max(pre_asset_sessions)
        expected_sessions = {
            session for session in pre_asset_sessions if session >= listing
        }
        raw_dates = raw_dates_by_code.get(code, set())
        raw_pre = {timestamp for timestamp in raw_dates if timestamp < asset_start}
        covered = expected_sessions & raw_dates
        missing = expected_sessions - raw_dates
        if not expected_sessions or not missing:
            raw_status = (
                "FULL_LOCAL_CALENDAR_GAP" if expected_sessions
                else "NO_REQUIRED_LOCAL_CALENDAR_SESSION"
            )
        elif covered:
            raw_status = "PARTIAL_LOCAL_CALENDAR_GAP"
        else:
            raw_status = "NO_PRE_GAP_DATA"

        watch_action = _action_coverage(watchlist_actions_by_code.get(code))
        legacy_action = _action_coverage(legacy_actions_by_code.get(code))
        gap_start = listing
        action_covered = False
        for coverage in (watch_action, legacy_action):
            if not coverage or not coverage["history_complete"]:
                continue
            start = coverage["start"]
            end = coverage["end"]
            if start and end and _day(start) <= gap_start and _day(end) >= gap_end:
                action_covered = True
        action_status = "COVERED" if action_covered else "MISSING"
        start_candidates = [
            coverage["start"]
            for coverage in (watch_action, legacy_action)
            if coverage and coverage["start"]
        ]
        local_action_start = min(start_candidates) if start_candidates else None

        blockers = []
        if raw_status in {"NO_PRE_GAP_DATA", "PARTIAL_LOCAL_CALENDAR_GAP"}:
            blockers.append(
                "LOCAL_RAW_HISTORY_MISSING"
                if raw_status == "NO_PRE_GAP_DATA"
                else "LOCAL_RAW_HISTORY_PARTIAL"
            )
        if action_status == "MISSING":
            blockers.append("PRE_GAP_CORPORATE_ACTION_EVIDENCE_MISSING")
        if listing < calendar_start:
            blockers.append("LISTING_BEFORE_LOCAL_CALENDAR_START")
        if action_status == "MISSING" and raw_status == "FULL_LOCAL_CALENDAR_GAP":
            next_step = "VERIFY_PRE_GAP_CORPORATE_ACTIONS_AND_REBUILD"
        elif action_status == "MISSING":
            next_step = "FETCH_TENCENT_PRE_GAP_RAW_AND_VERIFY_CORPORATE_ACTIONS"
        else:
            next_step = "REBUILD_ADJUSTED_HISTORY"

        rows.append({
            "code": code,
            "name": item.get("name"),
            "provider_symbol": item.get("provider_symbol"),
            "exchange": item.get("exchange"),
            "listing_date": item["listing_date"],
            "asset_history_start": item["source_window_start"],
            "gap_end_date": gap_end.isoformat(),
            "gap_calendar_days": (asset_start - listing).days,
            "listing_before_local_calendar_start": listing < calendar_start,
            "gap_expected_sessions_local_calendar": len(expected_sessions),
            "local_raw_earliest_date": min(raw_dates).isoformat() if raw_dates else None,
            "local_raw_latest_date_before_gap": (
                max(raw_pre).isoformat() if raw_pre else None
            ),
            "local_raw_pre_gap_sessions": len(raw_pre),
            "local_raw_covered_expected_sessions": len(covered),
            "local_raw_missing_expected_sessions": len(missing),
            "local_raw_status": raw_status,
            "watchlist_action_coverage_start": (
                watch_action["start"] if watch_action else None
            ),
            "legacy_action_coverage_start": (
                legacy_action["start"] if legacy_action else None
            ),
            "legacy_action_history_complete": bool(
                legacy_action and legacy_action["history_complete"]
            ),
            "pre_gap_action_evidence_status": action_status,
            "recorded_pre_gap_action_events": pre_gap_event_counts.get(code, 0),
            "blocking_reasons": blockers,
            "next_step": next_step,
            "local_corporate_action_coverage_start": local_action_start,
        })
    return rows


def collect_gap_report(root: Path = ROOT) -> dict:
    root = Path(root)
    results = calculate_etfs(None, root=root, lookback_years=None)
    truncated = [
        result for result in results
        if result["data_quality_status"] == "TRUNCATED"
    ]
    if not truncated:
        raise ValueError("no TRUNCATED ETF found in current full-history profile")
    provenance = results[0]["asset_provenance"]
    manifest_path = Path(provenance["asset_manifest"])
    if not manifest_path.is_absolute():
        manifest_path = root / manifest_path
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    asset_dir = manifest_path.parent
    sessions = sorted(
        timestamp.date()
        for timestamp in pd.to_datetime(
            pd.read_csv(asset_dir / manifest["calendar"]["csv"])["trade_date"]
        )
    )
    raw_dates = {
        result["symbol"]: _load_raw_dates(root, result["symbol"])
        for result in truncated
    }
    watchlist_actions, event_counts, legacy_actions = _load_actions(root)
    rows = build_gap_rows(
        manifest=manifest,
        truncated_results=truncated,
        sessions=sessions,
        raw_dates_by_code=raw_dates,
        watchlist_actions_by_code=watchlist_actions,
        legacy_actions_by_code=legacy_actions,
        pre_gap_event_counts=event_counts,
    )
    raw_counts = {}
    for row in rows:
        raw_counts[row["local_raw_status"]] = raw_counts.get(row["local_raw_status"], 0) + 1
    action_counts = {}
    for row in rows:
        status = row["pre_gap_action_evidence_status"]
        action_counts[status] = action_counts.get(status, 0) + 1
    return {
        "report_version": REPORT_VERSION,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "asset_trade_date": provenance.get("asset_trade_date"),
        "asset_release_version": provenance.get("asset_release_version"),
        "asset_manifest": provenance.get("asset_manifest"),
        "asset_manifest_sha256": provenance.get("asset_manifest_sha256"),
        "asset_history_start": manifest["instruments"][0]["source_window_start"],
        "local_calendar_start": sessions[0].isoformat(),
        "local_calendar_end": sessions[-1].isoformat(),
        "summary": {
            "total_truncated": len(rows),
            "total_expected_gap_sessions_local_calendar": sum(
                row["gap_expected_sessions_local_calendar"] for row in rows
            ),
            "local_raw_covered_expected_sessions": sum(
                row["local_raw_covered_expected_sessions"] for row in rows
            ),
            "local_raw_missing_expected_sessions": sum(
                row["local_raw_missing_expected_sessions"] for row in rows
            ),
            "local_raw_status_counts": dict(sorted(raw_counts.items())),
            "pre_gap_action_evidence_counts": dict(sorted(action_counts.items())),
            "listing_before_local_calendar_start": sum(
                row["listing_before_local_calendar_start"] for row in rows
            ),
        },
        "rows": rows,
    }


def write_gap_report(report: dict, output_dir: Path) -> tuple[Path, Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = str(report["asset_trade_date"]).replace("-", "")
    json_path = output_dir / f"etf_risk_history_gaps_{stamp}.json"
    csv_path = output_dir / f"etf_risk_history_gaps_{stamp}.csv"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    with csv_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for row in report["rows"]:
            exported = dict(row)
            exported["blocking_reasons"] = ";".join(row["blocking_reasons"])
            writer.writerow({field: exported.get(field) for field in CSV_FIELDS})
    return csv_path, json_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    report = collect_gap_report(args.root)
    output_dir = args.output_dir or (args.root / OUTPUT_DIR)
    csv_path, json_path = write_gap_report(report, output_dir)
    summary = report["summary"]
    print(
        f"Wrote {csv_path} and {json_path}: "
        f"{summary['total_truncated']} TRUNCATED ETFs, "
        f"{summary['local_raw_status_counts']}"
    )


if __name__ == "__main__":
    main()
