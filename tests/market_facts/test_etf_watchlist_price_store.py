from decimal import Decimal
from pathlib import Path

import pytest

from src.market_facts.etf_watchlist import (
    choose_split_effective,
    classify_original_gap,
    compare_metric_to_input,
    metric_snapshot,
    parse_cash_terms,
    parse_split_terms,
    parse_watchlist_csv,
    resolve_listing,
)


def test_watchlist_reader_preserves_input_order_and_rejects_duplicates(tmp_path):
    path = tmp_path / "metrics.csv"
    path.write_text(
        "代码,ETF简称,现价,MA1,MA30,MA50,MA200,偏离MA200,状态\n"
        "513290,纳指生物,1.913,1.913,1.8,1.7,1.6,0.1,完整\n"
        "512800,银行ETF,0.913,0.913,0.9,0.8,,,200日窗口缺价\n",
        encoding="utf-8-sig",
    )
    rows = parse_watchlist_csv(path)
    assert [row["code"] for row in rows] == ["513290", "512800"]
    assert rows[1]["original_status"] == "200日窗口缺价"
    assert rows[1]["original_metrics"]["MA200"] == ""
    path.write_text(
        "代码,ETF简称,现价,MA1,MA30,MA50,MA200,偏离MA200,状态\n"
        "513290,纳指生物,1.913,1.913,1.8,1.7,1.6,0.1,完整\n"
        "513290,重复,1.913,1.913,1.8,1.7,1.6,0.1,完整\n",
        encoding="utf-8-sig",
    )
    with pytest.raises(ValueError, match="duplicate"):
        parse_watchlist_csv(path)


def test_listing_resolution_uses_roster_then_sse_supplement():
    roster = {"510050": {"exchange": "SSE", "listing_date": ""},
              "159915": {"exchange": "SZSE", "listing_date": "2011-12-09"}}
    sse = {"510050": {"listing_date": "2004-12-30",
                      "listing_evidence": "https://example.test/510050.pdf"}}
    assert resolve_listing("510050", "SSE", roster, sse)["listing_date"] == "2004-12-30"
    assert resolve_listing("159915", "SZSE", roster, sse)["listing_source"] == "exchange_roster"
    with pytest.raises(ValueError, match="absent"):
        resolve_listing("510300", "SSE", roster, sse)


def test_cash_terms_accept_per_ten_and_per_share_but_reject_conflicts():
    text = ("本次分红方案（单位：元/10份基金份额）1.2300\n"
            "权益登记日 2026年1月16日\n"
            "除息日 2026年1月19日\n")
    assert parse_cash_terms(text) == ("2026-01-19", "0.1230")
    assert parse_cash_terms("除息日 2026年1月19日 每份基金份额派发 0.0123 元") == (
        "2026-01-19", "0.0123")
    assert parse_cash_terms(
        "除息日 2025 年 9 月 17 日\n"
        "本次分红方案（单位：元/10 份基金份\n0.120\n额）\n"
    ) == ("2025-09-17", "0.012")
    conflict = ("本次分红方案（单位：元/10份基金份额）1.2300\n"
                "每10份基金份额分红1.2400元\n"
                "除息日 2026年1月19日\n")
    assert parse_cash_terms(conflict) is None
    assert parse_cash_terms("除息日 2026年1月19日 分红方案见其他公告") is None


def test_split_terms_cover_ratio_date_forms_and_share_merges():
    assert parse_split_terms(
        "本基金本次基金份额拆分比例为1:3，即每1份基金份额拆为3份。"
        "份额拆分日（2026年7月14日）"
    ) == ("2026-07-14", "3")
    assert parse_split_terms(
        "本基金本次基金份额拆分比例为3，即每1份基金份额拆成3份。"
        "权益登记日（拆分当日，即2026年7月17日）"
    ) == ("2026-07-17", "3")
    assert parse_split_terms(
        "份额合并权益登记日（2026年4月14日）"
        "合并比例为0.94231553。"
    ) == ("2026-04-14", "0.94231553")
    assert parse_split_terms(
        "以2024年11月29日为权益登记日，本次基金份额拆分比例为1:2.5"
    ) == ("2024-11-29", "2.5")
    assert parse_split_terms("关于更新招募说明书中基金份额折算部分的公告") is None


def test_split_effective_requires_price_discontinuity():
    sessions = ["2026-07-16", "2026-07-17", "2026-07-20", "2026-07-21"]
    raw = {"2026-07-16": Decimal("1.90"), "2026-07-17": Decimal("1.93"),
           "2026-07-20": Decimal("0.643"), "2026-07-21": Decimal("0.65")}
    chosen = choose_split_effective(raw, sessions, "2026-07-17", Decimal("3"))
    assert chosen["effective"] == "2026-07-20"
    assert chosen["previous_session"] == "2026-07-17"
    assert choose_split_effective(
        {"2026-07-17": Decimal("1.93"), "2026-07-20": Decimal("1.94")},
        sessions, "2026-07-17", Decimal("3")) is None


def test_metric_snapshot_uses_last_n_quoted_closes_and_reports_missing_windows():
    dates = [f"2026-01-{day:02d}" for day in range(1, 31)]
    closes = [Decimal("1.000") + Decimal(day) / 1000 for day in range(30)]
    result = metric_snapshot(dates, closes, dates[-1])
    assert result["observations"] == 30
    assert result["ma30"] is not None
    assert result["ma50"] is None
    assert result["deviation_ma30"] is not None
    with pytest.raises(ValueError, match="target"):
        metric_snapshot(dates, closes, "2026-02-01")


def test_gap_classification_keeps_listing_and_provider_gaps_separate():
    base = dict(listing_date="2026-04-10", first_trade_date="2026-04-10",
                target="2026-11-27", observed_sessions=156,
                expected_sessions=156, missing_sessions=(), target_available=True)
    assert classify_original_gap(**base)["classification"] == "LISTING_HISTORY_INSUFFICIENT"
    assert classify_original_gap(**{**base, "missing_sessions": ["2026-05-06"]})[
        "classification"] == "PROVIDER_OR_SUSPENSION_GAP"
    assert classify_original_gap(**{**base, "observed_sessions": 200})[
        "classification"] == "ORIGINAL_WINDOW_GAP_NOT_REPRODUCED"
    assert classify_original_gap(**{**base, "target_available": False})[
        "classification"] == "TARGET_PRICE_MISSING"


def test_input_metric_comparison_uses_quote_and_float_tolerances():
    ours = {"current_close": "1.913", "ma200": "1.614160000001",
            "deviation_ma200": "0.1851365416068"}
    original = {"现价": "1.913", "MA200": "1.61416",
                "偏离MA200": "0.18513654160678006"}
    result = compare_metric_to_input(ours, original)
    assert result["current_close"]["status"] == "MATCH"
    assert result["ma200"]["status"] == "MATCH"
    assert result["deviation_ma200"]["status"] == "MATCH"
    result = compare_metric_to_input({**ours, "ma200": "1.62"}, original)
    assert result["ma200"]["status"] == "DIFFERS"
