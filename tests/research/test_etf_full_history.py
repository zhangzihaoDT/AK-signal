from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from src.market_facts.etf_adjusted import (
    discover_annual_reports,
    normalize_code,
    parse_share_change_section,
    scan_adjustment_differences,
    resolve_identity,
)
from src.market_facts.etf_adjusted.corporate_actions.annual_reports import (
    parse_distribution_checks,
    parse_other_major_events,
)


def test_normalize_code_and_scan_adjustment_differences():
    assert normalize_code("159611") == ("159611", None)
    assert normalize_code(" 159611.sz ") == ("159611", "SZ")
    with pytest.raises(ValueError):
        normalize_code("15961")

    sessions = ["2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07"]
    raw = {day: Decimal("1.000") for day in sessions}
    same = scan_adjustment_differences(raw, dict(raw), sessions=sessions,
                                       start=sessions[0], end=sessions[-1])
    assert same["classification"] == "NO_EVENT_CANDIDATE"
    assert same["close_differences"] == 0
    assert same["difference_intervals"] == []

    qfq = dict(raw)
    qfq["2026-01-02"] = Decimal("0.980")
    qfq["2026-01-05"] = Decimal("0.981")
    diff = scan_adjustment_differences(raw, qfq, sessions=sessions,
                                       start=sessions[0], end=sessions[-1])
    assert diff["classification"] == "EVENT_CANDIDATE"
    assert diff["close_differences"] == 2
    assert diff["difference_intervals"] == [{
        "start": "2026-01-02",
        "end": "2026-01-05",
        "sessions": 2,
        "max_abs_difference": "0.020",
        "first_raw": "1.000",
        "first_qfq": "0.980",
        "last_raw": "1.000",
        "last_qfq": "0.981",
        "candidate_event_session_after_interval": "2026-01-06",
    }]
    missing = scan_adjustment_differences(
        {day: raw[day] for day in sessions[:-1]}, qfq,
        sessions=sessions, start=sessions[0], end=sessions[-1],
    )
    assert missing["classification"] == "INSUFFICIENT_DATA"
    assert missing["missing_expected_in_raw"] == ["2026-01-07"]


def test_parse_share_changes_standard_and_listing_year():
    standard = (
        "§10 开放式基金份额变动 本报告期期初基金份额总额 2,268,762,900.00 "
        "本报告期基金总申购份额 2,448,000,000.00 "
        "减：本报告期基金总赎回份额 3,161,600,000.00 "
        "本报告期基金拆分变动份额 - "
        "本报告期期末基金份额总额 1,555,162,900.00"
    )
    parsed = parse_share_change_section(standard)
    assert parsed["opening_shares"] == "2268762900.00"
    assert parsed["closing_shares"] == "1555162900.00"
    assert parsed["split_change_declared"] == "-"
    assert parsed["difference"] == "0.00"

    listing_year = (
        "基金合同生效日(2024 年3 月27 日)基金份额总额 413,203,689.00 "
        "基金合同生效日起至报告期期末基金总申购份额 358,200,000.00 "
        "减：基金合同生效日起至报告期期末基金总赎回份额 388,200,000.00 "
        "基金合同生效日起至报告期期末基金拆分变动份额 - "
        "本报告期期末基金份额总额 383,203,689.00"
    )
    parsed = parse_share_change_section(listing_year)
    assert parsed["opening_shares"] == "413203689.00"
    assert parsed["closing_shares"] == "383203689.00"
    assert parsed["difference"] == "0.00"
    assert parse_share_change_section("missing fields") is None


def test_distribution_and_other_major_event_parsing():
    text = (
        "3.3 过去三年基金的利润分配情况\n本基金过去三年未进行利润分配。\n"
        "§4 管理人报告\n"
        "7.4.11 利润分配情况\n第 43页 共 66页\n本基金本报告期内未进行利润分配。\n"
        "7.4.12 期末持有的流通受限证券\n"
        "11.8 其他重大事件\n序号 公告事项 日期\n1 流动性服务商公告 2024-01-05\n"
        "§12 影响投资者决策的其他重要信息"
    )
    checks = parse_distribution_checks(text)
    assert checks["3.3"]["no_distribution_confirmed"] is True
    assert checks["7.4.11"]["no_distribution_confirmed"] is True
    events = parse_other_major_events(text)
    assert events["found"] is True
    assert events["action_keyword_hits"] == []
    assert events["notice_entries_detected"] == 1

    disclosed = text.replace("本基金过去三年未进行利润分配。", "2024年每10份分红0.5元。")
    assert parse_distribution_checks(disclosed)["3.3"]["no_distribution_confirmed"] is False


def test_discover_annual_reports_required_years_and_dedup():
    index = {"announcements": [
        {"title": "某某基金2022年年度报告", "date": "2023-03-30", "url": "u2022"},
        {"title": "某某基金2023年年度报告", "date": "2024-03-29", "url": "u2023-old"},
        {"title": "某某基金2023年年度报告（更新）", "date": "2024-04-01", "url": "u2023-new"},
        {"title": "某某基金2024年年度报告摘要", "date": "2025-03-29", "url": "summary"},
        {"title": "关于旗下基金2024年年度报告提示性公告", "date": "2025-03-29", "url": "notice"},
        {"title": "某某基金2025年年度报告", "date": "2026-03-30", "url": "u2025"},
    ]}
    found = discover_annual_reports(index, "2022-01-07", "2026-12-14")
    assert found["required_years"] == [2022, 2023, 2024, 2025]
    assert found["by_year"][2023]["url"] == "u2023-new"
    assert 2024 in found["missing_years"]
    assert found["missing_years"] == [2024]


def test_resolve_identity_from_latest_watchlist_manifest(tmp_path):
    state = tmp_path / "data/sources/etf_adjusted/v1.1/watchlist_daily_750k"
    version = state / "versions" / "20261214-test"
    asset = version / "asset"
    asset.mkdir(parents=True)
    (state / "latest").symlink_to(Path("versions") / version.name)
    (asset / "manifest.json").write_text(
        '{"as_of":"2026-12-14","completed_through":"2026-12-14","instruments":[{'
        '"symbol":"159611","provider_symbol":"159611.SZ","exchange":"SZSE",'
        '"name":"电力ETF广发","listing_date":"2022-01-07"}]}',
        encoding="utf-8",
    )
    identity = resolve_identity("159611", tmp_path)
    assert identity["provider_symbol"] == "159611.SZ"
    assert identity["listing_date"] == "2022-01-07"
    assert identity["target"] == "2026-12-14"
    with pytest.raises(ValueError):
        resolve_identity("159611.SH", tmp_path)
