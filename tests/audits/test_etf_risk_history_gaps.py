import csv
import json
from datetime import date
from pathlib import Path

from scripts.audits.etf_risk_history_gaps import (
    build_gap_rows,
    write_gap_report,
)


def _day(text):
    return date.fromisoformat(text)


def _manifest(codes_and_listing):
    return {
        "calendar": {"csv": "sessions.csv"},
        "instruments": [
            {
                "symbol": code,
                "name": f"ETF {code}",
                "provider_symbol": f"{code}.SH",
                "exchange": "SSE",
                "listing_date": listing,
                "source_window_start": "2024-11-27",
            }
            for code, listing in codes_and_listing
        ],
    }


def test_gap_rows_classify_local_raw_and_action_coverage():
    sessions = [
        _day("2024-11-19"), _day("2024-11-20"), _day("2024-11-21"),
        _day("2024-11-22"), _day("2024-11-25"), _day("2024-11-26"),
        _day("2024-11-27"),
    ]
    manifest = _manifest([
        ("A", "2024-11-20"), ("B", "2024-11-21"), ("C", "2024-11-20"),
        ("D", "2024-11-20"), ("E", "2024-11-18"),
    ])
    truncated = [{"symbol": code} for code in ("A", "B", "C", "D", "E")]
    raw_dates = {
        "A": {_day("2024-11-20"), _day("2024-11-21"), _day("2024-11-22"),
              _day("2024-11-25"), _day("2024-11-26")},
        "B": {_day("2024-11-21")},
        "C": {_day("2026-07-24")},
        "D": {_day("2024-11-20"), _day("2024-11-21"), _day("2024-11-22"),
              _day("2024-11-25"), _day("2024-11-26")},
        "E": {_day("2024-11-19"), _day("2024-11-20"), _day("2024-11-21"),
              _day("2024-11-22"), _day("2024-11-25"), _day("2024-11-26")},
    }
    watch_actions = {
        code: {"coverage_start": "2024-11-27", "coverage_end": "2026-11-27",
               "history_complete": True}
        for code in ("A", "B", "C", "D", "E")
    }
    legacy_actions = {
        "D": {"coverage_start": "2024-11-20", "coverage_end": "2024-11-26",
              "history_complete": True},
    }
    rows = {
        row["code"]: row for row in build_gap_rows(
            manifest=manifest,
            truncated_results=truncated,
            sessions=sessions,
            raw_dates_by_code=raw_dates,
            watchlist_actions_by_code=watch_actions,
            legacy_actions_by_code=legacy_actions,
            pre_gap_event_counts={"A": 1},
        )
    }

    assert rows["A"]["local_raw_status"] == "FULL_LOCAL_CALENDAR_GAP"
    assert rows["A"]["gap_expected_sessions_local_calendar"] == 5
    assert rows["A"]["local_raw_missing_expected_sessions"] == 0
    assert rows["A"]["pre_gap_action_evidence_status"] == "MISSING"
    assert rows["A"]["blocking_reasons"] == [
        "PRE_GAP_CORPORATE_ACTION_EVIDENCE_MISSING"
    ]
    assert rows["A"]["next_step"] == "VERIFY_PRE_GAP_CORPORATE_ACTIONS_AND_REBUILD"
    assert rows["A"]["recorded_pre_gap_action_events"] == 1

    assert rows["B"]["local_raw_status"] == "PARTIAL_LOCAL_CALENDAR_GAP"
    assert rows["B"]["local_raw_covered_expected_sessions"] == 1
    assert rows["B"]["local_raw_missing_expected_sessions"] == 3
    assert "LOCAL_RAW_HISTORY_PARTIAL" in rows["B"]["blocking_reasons"]
    assert rows["B"]["next_step"] == "FETCH_TENCENT_PRE_GAP_RAW_AND_VERIFY_CORPORATE_ACTIONS"

    assert rows["C"]["local_raw_status"] == "NO_PRE_GAP_DATA"
    assert rows["C"]["local_raw_pre_gap_sessions"] == 0
    assert "LOCAL_RAW_HISTORY_MISSING" in rows["C"]["blocking_reasons"]

    assert rows["D"]["pre_gap_action_evidence_status"] == "COVERED"
    assert rows["D"]["blocking_reasons"] == []
    assert rows["D"]["next_step"] == "REBUILD_ADJUSTED_HISTORY"

    assert rows["E"]["listing_before_local_calendar_start"] is True
    assert rows["E"]["gap_expected_sessions_local_calendar"] == 6
    assert "LISTING_BEFORE_LOCAL_CALENDAR_START" in rows["E"]["blocking_reasons"]


def test_write_gap_report_outputs_csv_and_json(tmp_path):
    report = {
        "report_version": "1.0",
        "asset_trade_date": "2026-12-14",
        "summary": {"total_truncated": 0},
        "rows": [{
            "code": "510300",
            "name": "300ETF",
            "provider_symbol": "510300.SH",
            "exchange": "SSE",
            "listing_date": "2012-05-28",
            "asset_history_start": "2024-11-27",
            "gap_end_date": "2024-11-26",
            "gap_calendar_days": 4566,
            "listing_before_local_calendar_start": True,
            "gap_expected_sessions_local_calendar": 2406,
            "local_raw_earliest_date": "2020-01-02",
            "local_raw_latest_date_before_gap": "2024-11-26",
            "local_raw_pre_gap_sessions": 1186,
            "local_raw_covered_expected_sessions": 1186,
            "local_raw_missing_expected_sessions": 1220,
            "local_raw_status": "PARTIAL_LOCAL_CALENDAR_GAP",
            "watchlist_action_coverage_start": "2024-11-27",
            "legacy_action_coverage_start": None,
            "legacy_action_history_complete": False,
            "local_corporate_action_coverage_start": "2024-11-27",
            "pre_gap_action_evidence_status": "MISSING",
            "recorded_pre_gap_action_events": 0,
            "blocking_reasons": [
                "LOCAL_RAW_HISTORY_PARTIAL",
                "PRE_GAP_CORPORATE_ACTION_EVIDENCE_MISSING",
                "LISTING_BEFORE_LOCAL_CALENDAR_START",
            ],
            "next_step": "FETCH_TENCENT_PRE_GAP_RAW_AND_VERIFY_CORPORATE_ACTIONS",
        }],
    }
    csv_path, json_path = write_gap_report(report, tmp_path)
    assert csv_path.name == "etf_risk_history_gaps_20261214.csv"
    assert json_path.name == "etf_risk_history_gaps_20261214.json"
    loaded = json.loads(json_path.read_text(encoding="utf-8"))
    assert loaded["rows"][0]["code"] == "510300"
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        row = next(csv.DictReader(stream))
    assert row["code"] == "510300"
    assert row["local_raw_status"] == "PARTIAL_LOCAL_CALENDAR_GAP"
    assert "PRE_GAP_CORPORATE_ACTION_EVIDENCE_MISSING" in row["blocking_reasons"]
