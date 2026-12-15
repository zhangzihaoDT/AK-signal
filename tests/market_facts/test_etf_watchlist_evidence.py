import hashlib
import json
from copy import deepcopy

import pytest

from scripts.validation import etf_watchlist_price_store as store
from scripts.validation.etf_watchlist_evidence import (
    DisclosureArchive,
    disclosure_window,
    require_ledger_match,
    suspension_fact,
    suspension_status,
)


@pytest.mark.parametrize("change", [
    None,
    {"cash_per_share": "0.01"},
    {"effective_date": "2025-02-07"},
    {"cash_unit": "pre_split_share"},
    {"joint_order": ["cash", "split"]},
    {"new_to_old_ratio": "3"},
])
def test_stale_complete_flag_does_not_override_event_replay(change):
    event = {"symbol": "159922.SZ", "effective_date": "2025-02-06",
             "cash_per_share": "0.10", "new_to_old_ratio": None,
             "cash_unit": "post_split_share", "joint_order": ["split", "cash"]}
    events = [event]
    coverage = [{"history_complete": True, "event_count": 1}]
    saved = [{**event, **change}] if change is not None else []
    with pytest.raises(ValueError, match="event ledger"):
        require_ledger_match(saved, coverage, events, coverage)


def sse_archive(tmp_path):
    ledger = {}
    for page in (1, 2):
        response = tmp_path / f"page-{page}.json"
        body = {"pageHelp": {"pageNo": page, "pageCount": 2, "total": 2, "data": [{
            "SECURITY_CODE": "510300", "TITLE": "公告", "SSEDATE": "2025-02-05",
            "URL": f"/announcements/{page}.pdf",
        }]}}
        response.write_text(json.dumps(body))
        ledger[f"sse.index.510300.{page}"] = [{
            "status": "OK", "http_status": 200, "url": store.SSE_INDEX,
            "response": response.name, "sha256": hashlib.sha256(response.read_bytes()).hexdigest(),
            "data": store.sse_payload(page, "510300", "2024-08-29", "2026-11-27"),
        }]
    return ledger


@pytest.mark.parametrize("change", ["missing-page", "missing-file", "digest", "window"])
def test_index_replay_requires_original_pagination_and_window(tmp_path, change):
    ledger = sse_archive(tmp_path)
    first = ledger["sse.index.510300.1"][0]
    broken = deepcopy(ledger)
    if change == "missing-page":
        del broken["sse.index.510300.2"]
    elif change == "missing-file":
        (tmp_path / first["response"]).unlink()
    elif change == "digest":
        (tmp_path / first["response"]).write_text("{}")
    else:
        broken["sse.index.510300.1"][0]["data"]["START_DATE"] = "2024-09-01"
    archive = DisclosureArchive(tmp_path, broken)
    with pytest.raises(ValueError, match="missing|mismatch"):
        store.sse_index(tmp_path, None, {}, "510300", "2024-08-29", "2026-11-27",
                        0, fetch=archive.fetch)


def test_coverage_start_uses_listing_and_target_is_pinned():
    watchlist = {"window_start": "2024-11-27", "as_of": "2026-11-27"}
    record = {"listing_date": "2026-04-01"}
    assert disclosure_window(record, watchlist, "2026-11-27") == (
        "2026-04-01", "2026-01-01")
    with pytest.raises(ValueError, match="anchor mismatch"):
        disclosure_window(record, watchlist, "2026-11-26")


@pytest.mark.parametrize("clause", [
    "2025年1月24日开市起停牌至10:30，10:30起复牌。",
    "2025年1月24日10:30起停牌至当日收市。",
    "2025年1月24日开市起停牌，复牌时间另行公告。",
    "2025年1月24日开市起停牌，并将于2025年1月24日10:30起复牌。",
])
def test_unknown_or_partial_session_does_not_explain_whole_day(clause):
    assert suspension_fact(f"基金代码：159529。{clause}", "159529") is None


def test_suspension_uses_actual_day_security_and_positive_volume():
    text = ("公告日期2025年1月23日。基金代码：159529。"
            "2025年1月24日开市起停牌至当日收市。")
    fact = suspension_fact(text, "159529")
    assert fact["suspension_date"] == "2025-01-24"
    assert suspension_fact(text, "510300") is None
    assert suspension_status(fact, {"2025-01-24"}) == "OFFICIAL_SUSPENSION_VOLUME_CONFLICT"
    assert suspension_status(fact, {"2025-01-23"}) == "OFFICIAL_FULL_DAY_SUSPENSION"


def test_later_resumption_requires_code_bound_corroboration():
    later = "2025年9月11日开市起停牌，并将自2025年9月12日10:30起复牌。"
    prior = "基金代码：159583。计票之日（2025年9月11日）开市起至公告日停牌。"
    assert suspension_fact(later, "159583") is None
    assert suspension_fact(later, "159529", corroborating_text=prior) is None
    fact = suspension_fact(later, "159583", corroborating_text=prior)
    assert (fact["suspension_date"], fact["resume_date"], fact["resume_time"]) == (
        "2025-09-11", "2025-09-12", "10:30")


def test_result_notice_10_30_is_bound_to_its_announcement_day_not_halt_day():
    april_stop = (
        "基金代码：159547。第二次停牌时间为基金份额持有人大会计票之日"
        "（2025年4月8日）开市起停牌，基金份额持有人大会决议生效公告日上午"
        "10:30起复牌。"
    )
    april_result = (
        "华夏中证红利低波动ETF基金份额持有人大会表决结果暨决议生效公告。"
        "本基金已自本次基金份额持有人大会计票之日（2025年4月8日）开市起停牌，"
        "并将自本公告发布日（2025年4月9日）上午10:30起复牌。"
    )
    fact = suspension_fact(
        april_stop, "159547", corroborating_text=april_result,
        corroborating_date="2025-04-09",
    )
    assert (fact["suspension_date"], fact["resume_date"], fact["resume_time"]) == (
        "2025-04-08", "2025-04-09", "10:30")
    assert fact["resume_date_source"] == "issuer_document_text"

    july_stop = (
        "基金代码：159547。本基金将自本次基金份额持有人大会计票之日"
        "（2025年7月24日）上午开市起至基金份额持有人大会表决结果公告日上午"
        "10:30停牌，10:30起复牌。"
    )
    july_result = "华夏中证红利低波动ETF基金份额持有人大会表决结果暨决议生效公告。"
    fact = suspension_fact(
        july_result, "159547", corroborating_text=july_stop,
        corroborating_date="2025-07-24", announcement_date="2025-07-25",
    )
    assert (fact["suspension_date"], fact["resume_date"], fact["resume_time"]) == (
        "2025-07-24", "2025-07-25", "10:30")
    assert fact["resume_date_source"] == "issuer_announcement_index_date"


def test_explicit_result_day_range_proves_prior_session_halt():
    result = (
        "基金代码：159552。本基金自本次基金份额持有人大会计票之日"
        "（2025年4月23日）上午开市起至持有人大会表决结果公告日"
        "（2025年4月24日）上午10:30停牌，10:30后复牌。"
    )
    fact = suspension_fact(result, "159552", announcement_date="2025-04-24")
    assert (fact["suspension_date"], fact["resume_date"], fact["resume_time"]) == (
        "2025-04-23", "2025-04-24", "10:30")
    assert fact["resume_date_source"] == "issuer_document_text"


def test_result_day_without_bound_stop_notice_does_not_explain_gap():
    result = (
        "基金代码：159547。表决结果公告日（2025年4月9日）上午10:30复牌。"
    )
    assert suspension_fact(
        result, "159547", announcement_date="2025-04-09"
    ) is None
