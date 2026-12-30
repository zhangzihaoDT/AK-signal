from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import struct

import pandas as pd
import pytest

from src.research import etf_watchlist_anchor as anchor

SH = anchor.SHANGHAI
DAY = "2026-12-29"
CODES = {"510300", "159915"}


def raw_sha(raw):
    return sha256(raw).hexdigest()


def make_batch(**overrides):
    fields = {
        "provider": "tushare", "endpoint": "fund_daily", "trade_date": DAY,
        "observed_at": "2026-12-29T21:10:00+08:00", "raw_sha256": "a" * 64,
        "closes": {"510300": "4.123", "159915": "1.234"},
    }
    fields.update(overrides)
    return anchor.build_anchor_batch(**fields)


def test_anchor_batch_contract_is_canonical_and_versioned():
    batch = make_batch()
    assert batch["contract"] == "anchor_close/v1"
    assert batch["codes"] == ["159915", "510300"]
    assert batch["price_basis"] == "unadjusted"
    assert anchor.validate_anchor_batch(batch)["code_count"] == 2
    assert batch["code_set_sha256"] == anchor._code_set_digest(["510300", "159915"])
    broken = json.loads(json.dumps(batch))
    broken["code_set_sha256"] = "0" * 64
    with pytest.raises(anchor.AnchorSourceError, match="code set"):
        anchor.validate_anchor_batch(broken)
    with pytest.raises(anchor.AnchorSourceError, match="finite and positive"):
        anchor.build_anchor_batch(**{**{k: v for k, v in {
            "provider": "tushare", "endpoint": "fund_daily", "trade_date": DAY,
            "observed_at": "2026-12-29T21:10:00+08:00", "raw_sha256": "a" * 64,
            "closes": {"510300": "0"},
        }.items()}})


def test_tushare_parser_and_exact_comparison():
    raw = json.dumps({"code": 0, "data": {
        "fields": ["ts_code", "trade_date", "close"],
        "items": [["510300.SH", "20261229", "4.123"], ["159915.SZ", "20261229", 1.234]],
    }}).encode()
    batch = anchor.parse_tushare_fund_daily(
        raw, trade_date=DAY, expected_codes=CODES,
        observed_at="2026-12-29T21:10:00+08:00",
    )
    assert batch["complete"] is True and batch["request_count"] == 1
    assert batch["raw_sha256"] == raw_sha(raw)
    assert batch["closes"] == {"159915": "1.234", "510300": "4.123"}
    sina = {"510300": "4.123", "159915": "1.234"}
    passed = anchor.compare_anchor_batch(batch, sina, CODES)
    assert passed["status"] == "PASS" and passed["publish_blocked"] is False
    assert passed["diff_count"] == 0 and passed["exact_match"] is True
    conflict = anchor.compare_anchor_batch(batch, {**sina, "510300": "4.124"}, CODES)
    assert conflict["status"] == "CONFLICT" and conflict["publish_blocked"] is True
    assert conflict["differences"] == [{
        "code": "510300", "sina_close": "4.124", "anchor_close": "4.123",
        "delta": "-0.001",
    }]
    incomplete = anchor.compare_anchor_batch(batch, sina, CODES | {"588000"})
    assert incomplete["status"] == "INCOMPLETE" and incomplete["differences"] == []
    assert incomplete["missing"] == ["588000"]


def test_tushare_parser_rejects_permission_truncation_duplicates_and_exchange():
    with pytest.raises(anchor.AnchorUnavailable) as raised:
        anchor.parse_tushare_fund_daily(
            json.dumps({"code": 40203, "msg": "no permission"}).encode(),
            trade_date=DAY, expected_codes=CODES,
        )
    assert raised.value.code == 40203
    fields = ["ts_code", "trade_date", "close"]
    too_many = json.dumps({"code": 0, "data": {"fields": fields, "items": [
        ["510300.SH", "20261229", 1.0],
    ] * 5000}}).encode()
    with pytest.raises(anchor.AnchorSourceError, match="truncated"):
        anchor.parse_tushare_fund_daily(too_many, trade_date=DAY, expected_codes=CODES)
    duplicate = json.dumps({"code": 0, "data": {"fields": fields, "items": [
        ["510300.SH", "20261229", 1.0], ["510300.SH", "20261229", 1.0],
    ]}}).encode()
    with pytest.raises(anchor.AnchorSourceError, match="duplicate"):
        anchor.parse_tushare_fund_daily(duplicate, trade_date=DAY, expected_codes=CODES)
    wrong_exchange = json.dumps({"code": 0, "data": {"fields": fields, "items": [
        ["510300.SZ", "20261229", 1.0],
    ]}}).encode()
    with pytest.raises(anchor.AnchorSourceError, match="exchange"):
        anchor.parse_tushare_fund_daily(wrong_exchange, trade_date=DAY, expected_codes=CODES)
    wrong_day = json.dumps({"code": 0, "data": {"fields": fields, "items": [
        ["510300.SH", "20261228", 1.0],
    ]}}).encode()
    with pytest.raises(anchor.AnchorSourceError, match="trade_date"):
        anchor.parse_tushare_fund_daily(wrong_day, trade_date=DAY, expected_codes=CODES)


def test_tushare_request_sends_one_bounded_fund_daily_query():
    seen = {}

    class Response:
        content = b'{"code": 0, "data": {"fields": [], "items": []}}'

        @staticmethod
        def raise_for_status():
            return None

    def post(url, json, timeout):
        seen.update(url=url, body=json, timeout=timeout)
        return Response()

    raw = anchor.fetch_tushare_fund_daily(DAY, "secret", post=post)
    assert raw_sha(raw) == sha256(Response.content).hexdigest()
    assert seen["url"] == "https://api.tushare.pro"
    assert seen["body"]["api_name"] == "fund_daily"
    assert seen["body"]["params"] == {"trade_date": "20261229"}
    assert "close" in seen["body"]["fields"]
    assert "secret" not in seen["body"]["params"]


def _tdx_record(day, close):
    return struct.pack("<IIIIIfII", int(day), 0, 0, 0, int(close), 0.0, 0, 0)


def test_tdx_package_reads_target_rows_and_exposes_missing(tmp_path):
    for market, code, close in (("sh", "510300", 4123), ("sz", "159915", 1234)):
        path = tmp_path / "vipdoc" / market / "lday" / f"{market}{code}.day"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_tdx_record("20261228", close - 1) + _tdx_record("20261229", close))
    batch = anchor.load_tdx_anchor(
        tmp_path, trade_date=DAY, expected_codes=CODES,
        price_scale=Decimal("0.001"), observed_at="2026-12-29T21:10:00+08:00",
    )
    assert batch["provider"] == "tdx" and batch["complete"] is True
    assert batch["request_count"] == 0 and batch["price_scale"] == "0.001"
    assert batch["closes"] == {"159915": "1.234", "510300": "4.123"}
    missing = anchor.load_tdx_anchor(
        tmp_path, trade_date=DAY, expected_codes=CODES | {"588000"},
    )
    assert missing["complete"] is False
    assert anchor.coverage(missing, CODES | {"588000"})["missing"] == ["588000"]
    with pytest.raises(anchor.AnchorSourceError, match="record length"):
        anchor.parse_tdx_day(b"bad")
    duplicate = _tdx_record("20261229", 1234) * 2
    with pytest.raises(anchor.AnchorSourceError, match="duplicated"):
        anchor.parse_tdx_day(duplicate)


def test_eastmoney_snapshot_is_preview_only(tmp_path):
    preview = anchor.eastmoney_preview(
        [{"fund_code": "510300", "date": DAY, "close": 4.123},
         {"fund_code": "159915", "date": "2026-12-28", "close": 1.2}],
        trade_date=DAY, expected_codes=CODES,
        observed_at="2026-12-29T20:45:00+08:00", raw_sha256="b" * 64,
    )
    assert preview["preview_only"] is True
    assert preview["price_basis"] == "snapshot_last_price"
    assert preview["closes"] == {"510300": "4.123"}
    assert preview["actual_date_counts"] == {DAY: 1, "2026-12-28": 1}
    with pytest.raises(anchor.AnchorSourceError, match="preview"):
        anchor.validate_anchor_batch(preview)
    result = anchor.compare_anchor_batch(preview, {"510300": "4.123"}, {"510300"})
    assert result["status"] == "NOT_COMPARABLE" and result["publish_blocked"] is True


def test_sina_anchor_reader_requires_sina_unadjusted_identity(tmp_path):
    frame = pd.DataFrame([
        {"fund_code": "510300", "date": DAY, "close": "4.123", "price_provider": "sina",
         "price_endpoint": "fund_etf_hist_sina", "series_price_basis": "unadjusted"},
        {"fund_code": "159915", "date": DAY, "close": "1.234", "price_provider": "sina",
         "price_endpoint": "fund_etf_hist_sina", "series_price_basis": "unadjusted"},
    ])
    frame.to_parquet(tmp_path / "sina_daily.parquet")
    assert anchor.load_sina_anchor(tmp_path, DAY) == {"510300": "4.123", "159915": "1.234"}
    frame.assign(series_price_basis="qfq").to_parquet(tmp_path / "sina_daily.parquet")
    with pytest.raises(anchor.AnchorSourceError, match="price basis"):
        anchor.load_sina_anchor(tmp_path, DAY)


def test_shadow_batch_and_comparison_are_separate_immutable_records(tmp_path):
    batch = make_batch(**{"observed_at": "2026-12-29T21:10:00+08:00"})
    raw = b"raw response"
    batch = make_batch(raw_sha256=raw_sha(raw))
    directory = anchor.record_shadow_batch(tmp_path, batch, raw_bytes=raw)
    assert directory.is_relative_to(tmp_path / "anchor_close/shadow")
    assert (directory / "raw").read_bytes() == raw
    assert anchor.record_shadow_batch(tmp_path, batch, raw_bytes=raw) == directory
    assert not (tmp_path / "latest").exists()
    conflict = anchor.compare_anchor_batch(batch, {"510300": "9.999", "159915": "1.234"}, CODES)
    anchor.record_comparison(tmp_path, batch, conflict)
    records = list(anchor.shadow_records(tmp_path))
    assert len(records) == 1 and records[0][1]["status"] == "CONFLICT"
    second = make_batch(observed_at="2026-12-30T08:30:00+08:00")
    anchor.record_shadow_batch(tmp_path, second)
    paths = anchor.write_validation_report(tmp_path)
    assert paths["html"].is_file() and "CONFLICT" in paths["html"].read_text()


def test_study_summary_records_readiness_revision_and_conflicts():
    def batch(trade_day, observed, closes, provider="tushare"):
        complete = set(closes) == CODES
        return anchor.build_anchor_batch(
            provider=provider, endpoint="fund_daily", trade_date=trade_day,
            observed_at=observed, raw_sha256="c" * 64, closes=closes,
            extra={"complete": complete, "request_count": 1},
        )

    records = [
        (batch("2026-12-29", "2026-12-29T21:30:00+08:00",
               {"510300": "4.123", "159915": "1.234"}), {"status": "PASS"}),
        (batch("2026-12-29", "2026-12-30T08:30:00+08:00",
               {"510300": "4.125", "159915": "1.234"}), {"status": "CONFLICT"}),
        (batch("2026-12-30", "2026-12-30T22:00:00+08:00",
               {"510300": "4.123"}), {"status": "INCOMPLETE"}),
    ]
    summary = anchor.study_summary(records=records, dates=["2026-12-29", "2026-12-30"],
                                   action_dates=["2026-12-29"])
    first = summary["dates"][0]
    assert first["ready_before_deadline"] is True and first["revised"] is True
    assert first["next_day_revised"] is True and first["conflict"] is True
    assert first["status"] == "CONFLICT" and first["pass"] is False
    assert first["corporate_action_conflict"] is True
    assert summary["dates"][1]["ready_before_deadline"] is False
    assert summary["dates"][1]["complete"] is False
    assert summary["dates"][1]["status"] == "INCOMPLETE"
    assert summary["totals"]["request_count"] == 3
    assert summary["totals"]["conflict_days"] == 1
    # The same day had an earlier PASS batch and a later CONFLICT: blocking
    # status wins, so this day is never counted in both totals.
    assert summary["totals"]["pass_days"] == 0
    assert summary["first_complete_window"][0] == "2026-12-29T21:30:00+08:00"


def test_study_summary_keeps_providers_separate_and_never_double_counts():
    def batch(trade_day, observed, closes, provider):
        return anchor.build_anchor_batch(
            provider=provider, endpoint="fund_daily" if provider == "tushare" else "vipdoc_lday_day",
            trade_date=trade_day, observed_at=observed, raw_sha256="c" * 64, closes=closes,
            extra={"complete": True, "request_count": 1},
        )

    records = [
        (batch("2026-12-29", "2026-12-29T21:30:00+08:00",
               {"510300": "4.123", "159915": "1.234"}, "tushare"), {"status": "PASS"}),
        (batch("2026-12-29", "2026-12-29T21:31:00+08:00",
               {"510300": "4.999", "159915": "1.234"}, "tdx"), {"status": "CONFLICT"}),
    ]
    mixed = anchor.study_summary(records=records, dates=["2026-12-29"])
    assert mixed["mixed_providers"] is True
    assert mixed["providers"] == ["tdx", "tushare"]
    assert "totals" not in mixed and "dates" not in mixed
    tushare = mixed["by_provider"]["tushare"]
    tdx = mixed["by_provider"]["tdx"]
    assert tushare["totals"]["pass_days"] == 1
    assert tushare["totals"]["conflict_days"] == 0
    assert tdx["totals"]["pass_days"] == 0
    assert tdx["totals"]["conflict_days"] == 1
    # A cross-provider digest difference is not a "revision" of either source.
    assert tushare["dates"][0]["revised"] is False
    assert tdx["dates"][0]["revised"] is False
    only_tdx = anchor.study_summary(
        records=records, dates=["2026-12-29"], provider="tdx",
    )
    assert only_tdx["provider"] == "tdx" and only_tdx["mixed_providers"] is False
    assert only_tdx["totals"]["conflict_days"] == 1
    assert list(only_tdx["by_provider"]) == ["tdx"]
    html = anchor.render_validation_html(mixed, [])
    assert "tushare" in html and "tdx" in html and "coverage complete" in html


def test_study_summary_requires_a_contiguous_calendar_window():
    from src.market_facts.calendar import SessionCalendar

    calendar = SessionCalendar.load(
        Path(__file__).resolve().parents[2] / "config/market_calendars/XSHG.json"
    )
    sessions = sorted(day.isoformat() for day in calendar.days if day.isoformat() <= DAY)[-20:]

    def batch(trade_day):
        return anchor.build_anchor_batch(
            provider="tushare", endpoint="fund_daily", trade_date=trade_day,
            observed_at=f"{trade_day}T21:30:00+08:00", raw_sha256="c" * 64,
            closes={"510300": "4.123", "159915": "1.234"},
            extra={"complete": True, "request_count": 1},
        )

    full = anchor.study_summary(
        records=[(batch(day), {"status": "PASS"}) for day in sessions],
        calendar=calendar, required_sessions=20,
    )
    assert len(full["dates"]) == 20
    assert full["coverage"]["window_sessions"] == 20
    assert full["coverage"]["contiguous_sessions"] is True
    assert full["coverage"]["missing_observation_dates"] == []
    assert full["coverage"]["complete"] is True
    assert full["totals"]["pass_days"] == 20

    one_day = anchor.study_summary(records=[(batch(sessions[0]), {"status": "PASS"})],
                                   calendar=calendar, required_sessions=20)
    assert len(one_day["dates"]) == 20
    assert one_day["coverage"]["complete"] is False
    assert len(one_day["coverage"]["missing_observation_dates"]) == 19
    assert one_day["totals"]["pass_days"] == 1

    gapped_dates = [day for position, day in enumerate(sessions) if position != 5]
    gapped = anchor.study_summary(
        records=[(batch(day), {"status": "PASS"}) for day in gapped_dates],
        dates=gapped_dates, calendar=calendar, required_sessions=20,
    )
    assert gapped["coverage"]["contiguous_sessions"] is False
    assert gapped["coverage"]["missing_session_dates"] == [sessions[5]]
    assert gapped["coverage"]["complete"] is False


def test_preview_is_never_written_as_a_release(tmp_path):
    preview = anchor.eastmoney_preview(
        [{"fund_code": "510300", "date": DAY, "close": 4.123}],
        trade_date=DAY, expected_codes=CODES,
        observed_at="2026-12-29T20:45:00+08:00", raw_sha256="d" * 64,
    )
    directory = anchor.record_shadow_batch(tmp_path, preview)
    assert directory.is_relative_to(tmp_path / "anchor_close")
    assert not (tmp_path / "versions").exists() and not (tmp_path / "latest").exists()
