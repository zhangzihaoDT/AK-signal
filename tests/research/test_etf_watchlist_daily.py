from argparse import Namespace
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from src.common import watchlist_runtime
from src.research import etf_watchlist_daily as daily


@pytest.fixture(autouse=True)
def isolated_binding(tmp_path, monkeypatch):
    monkeypatch.setattr(watchlist_runtime, "RUNTIME", tmp_path / "runtime")
    monkeypatch.setattr(watchlist_runtime, "PRODUCTION", tmp_path / "production")


def test_session_plan_uses_shanghai_close_and_all_pending_sessions():
    calendar = daily.SessionCalendar.load(daily.CALENDAR)
    monday, tuesday = date(2026, 11, 30), date(2026, 12, 1)
    before = datetime(2026, 12, 1, 14, 59, tzinfo=daily.SHANGHAI)
    after = datetime(2026, 12, 1, 15, 1, tzinfo=daily.SHANGHAI)
    assert daily.session_plan(calendar, tuesday, daily.BASE_DATE, before)[2] == "MARKET_NOT_CLOSED"
    assert daily.session_plan(calendar, tuesday, daily.BASE_DATE, after) == (
        tuesday, [monday, tuesday], "READY")
    assert daily.session_plan(calendar, date(2026, 11, 29), daily.BASE_DATE, after)[2] == "NON_TRADING_DAY"


def test_revision_and_non_session_prices_block_merging():
    symbol = "510300.SH"
    base = {"2026-11-27": Decimal("1.001")}
    delta = {"2026-11-27": Decimal("1.001"), "2026-11-30": Decimal("1.005")}
    assert daily.merge_raw(symbol, base, delta, ["2026-11-27"], ["2026-11-30"]) == delta
    with pytest.raises(ValueError, match="revision"):
        daily.merge_raw(symbol, base, {**delta, "2026-11-27": Decimal("1.002")},
                        ["2026-11-27"], ["2026-11-30"])
    with pytest.raises(ValueError, match="non-session"):
        daily.merge_raw(symbol, base, {**delta, "2026-11-28": Decimal("1.002")},
                        ["2026-11-27"], ["2026-11-30"])


def test_late_cash_and_split_recompute_through_existing_engine():
    symbol = "510300.SH"
    days = ["2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30"]
    raw = dict(zip(days, map(Decimal, ("2.100", "2.000", "1.000", "0.950"))))
    events = [{"symbol": symbol, "kind": "split", "effective_date": days[2],
               "new_to_old_ratio": "2", "source_event_date": days[1],
               "effective_date_status": "PENDING_PRICE_DISCONTINUITY_CHECK"}]
    late = {"symbol": symbol, "kind": "cash", "effective_date": days[1],
            "announcement_date": days[-1], "cash_per_share": "0.1"}
    assert daily.merge_event(events, late) == "CONFIRMED_EVENT"
    assert daily.merge_event(events, {**late, "cash_per_share": "0.100"}) == "DUPLICATE"
    with pytest.raises(ValueError, match="revision"):
        daily.merge_event(events, {**late, "cash_per_share": "0.2"})
    actions, joint, problems = daily.store.action_facts_for(symbol, events, days, raw)
    assert not problems
    values = daily.store.engine.adjust_affine(raw, actions, days[-1], same_day_order=joint)
    assert values[days[0]][0] == Decimal("1.000")
    assert values[days[1]][0] == Decimal("1.000")
    assert values[days[-1]][0] == raw[days[-1]]


def test_request_budget_and_resume_context(tmp_path):
    class Session:
        def request(self, *args):
            return args

    transport = daily.RequestBudget(Session(), 1, False)
    assert transport.get("archive") == ("GET", "archive")
    with pytest.raises(RuntimeError, match="budget"):
        transport.get("archive")
    with pytest.raises(RuntimeError, match="offline"):
        daily.RequestBudget(Session(), None, True).get("archive")
    daily.checkpoint_request(tmp_path, {"target": "2026-11-30"})
    daily.checkpoint_request(tmp_path, {"target": "2026-11-30"})
    with pytest.raises(ValueError, match="changed"):
        daily.checkpoint_request(tmp_path, {"target": "2026-12-01"})


def test_atomic_pointer_retains_previous_on_failure_and_supports_rollback(tmp_path, monkeypatch):
    previous = tmp_path / "versions" / "20261127-0000000000000000"
    current = previous.with_name("20261130-1111111111111111")
    previous.mkdir(parents=True)
    current.mkdir()
    monkeypatch.setattr(daily, "validate_release", lambda _: {"status": "ACCEPTED"})
    daily.point_latest(tmp_path, previous)
    assert daily.release_path(tmp_path) == previous

    original = daily.os.replace
    with monkeypatch.context() as fault:
        def fail_at_pointer(old, new):
            if Path(new).name == "latest":
                raise OSError("injected pointer switch failure")
            return original(old, new)
        fault.setattr(daily.os, "replace", fail_at_pointer)
        with pytest.raises(OSError, match="pointer"):
            daily.point_latest(tmp_path, current)
    assert daily.release_path(tmp_path) == previous
    daily.point_latest(tmp_path, current)
    assert daily.release_path(tmp_path) == current
    daily.point_latest(tmp_path, previous)
    assert daily.release_path(tmp_path) == previous


def test_failed_job_retains_latest_and_records_stale_date(tmp_path, monkeypatch):
    version = tmp_path / "versions" / "20261127-0123456789abcdef"
    version.mkdir(parents=True)
    monkeypatch.setattr(daily, "validate_release",
                        lambda _: {"status": "ACCEPTED", "trade_date": "2026-11-27"})
    daily.point_latest(tmp_path, version)

    def broken(*args):
        raise ValueError("injected rendered artifact failure")

    monkeypatch.setattr(daily, "run_version", broken)
    args = Namespace(status=False, dry_run=False, max_requests=2, offline=True,
                     replay=None, rollback=False, publish=True, publish_version=None,
                     review_from=None, date=date(2026, 11, 30))
    clock = datetime(2026, 11, 30, 16, tzinfo=daily.SHANGHAI)
    result = daily.execute(args, clock, state=tmp_path)
    assert result["status"] == "FAILED"
    assert result["stale"] is True
    assert result["data_trade_date"] == "2026-11-27"
    assert daily.release_path(tmp_path) == version
    assert daily.store.read_json(tmp_path / "last_run.json")["error"] == result["error"]
    args.date = daily.BASE_DATE
    assert daily.execute(args, clock, state=tmp_path)["status"] == "ALREADY_PUBLISHED"


def test_new_notice_uses_effective_day_and_conflicting_volume_blocks(tmp_path, monkeypatch):
    symbol = "510300.SH"
    day = "2026-11-30"
    notice = {"date": "2026-11-29", "url": "official-notice"}
    capture = {"response": "notice.pdf", "sha256": "digest", "started_at": "fetched"}
    content = "基金代码：510300。2026年11月30日开市起停牌至当日收市。"
    monkeypatch.setattr(daily, "capture_documents",
                        lambda *args: [(symbol, notice, False, True, capture, content)])
    indexes = {symbol: {"announcements": [notice]}}
    history = {"events": [], "suspensions": {}, "notices": {}}
    updated, evidence = daily.collect_facts(
        tmp_path, indexes, history, {}, None, 0, [day], {symbol: {}}, {symbol: set()}, day)
    assert updated["suspensions"][symbol][day]["announcement_date"] == "2026-11-29"
    assert evidence[0]["status"] == "OFFICIAL_FULL_DAY_SUSPENSION"
    with pytest.raises(ValueError, match="conflicting official suspension"):
        daily.collect_facts(
            tmp_path, indexes, history, {}, None, 0, [day],
            {symbol: {day: Decimal("1.1")}}, {symbol: {day}}, day)


def test_missing_day_prevents_candidate_manifest(tmp_path):
    symbol = "510300.SH"
    previous = {"instruments": [{"provider_symbol": symbol, "source_window_start": "2026-11-27"}]}
    raw = {symbol: {"2026-11-27": Decimal("1.0"), "2026-12-01": Decimal("1.1")}}
    sessions = ["2026-11-27", "2026-11-30", "2026-12-01"]
    asset = tmp_path / "asset"
    with pytest.raises(ValueError, match="unexplained gap.*2026-11-30"):
        daily.build_asset(asset, previous, raw, {"events": [], "suspensions": {}},
                          sessions, sessions[-1], {})
    assert not (asset / "manifest.json").exists()


def test_two_pending_sessions_reach_same_public_price_reader(tmp_path):
    symbol = "510300.SH"
    start, friday, monday, tuesday = ("2026-11-26", "2026-11-27", "2026-11-30", "2026-12-01")
    days = [start, friday, monday, tuesday]
    previous = {
        "watchlist_manifest_sha256": "fixture",
        "instruments": [{
            "provider_symbol": symbol, "symbol": "510300", "exchange": "SSE", "name": "ETF",
            "series_mode": "etf", "currency": "CNY", "price_basis": "adjusted_etf_close",
            "adjustment_method": "qfq", "source": "tencent_raw_day+aksignal_affine_engine",
            "source_endpoint": "newfqkline_get", "source_window_start": start,
            "listing_date": start, "listing_date_verified": True,
            "point_in_time_verified": False, "validation_scope": "close_only",
        }],
    }
    prior = {start: Decimal("1.005"), friday: Decimal("1.006")}
    observed = {friday: Decimal("1.006"), monday: Decimal("1.007"), tuesday: Decimal("1.008")}
    raw = daily.merge_raw(symbol, prior, observed, [friday], [monday, tuesday])
    asset = tmp_path / "asset"
    daily.build_asset(asset, previous, {symbol: raw}, {"events": [], "suspensions": {}},
                      days, tuesday, {"pending_sessions": [monday, tuesday]})
    _, prices = daily.read_watchlist_adjusted_batch(asset / "manifest.json", date.fromisoformat(tuesday))
    assert [str(row["trade_date"]) for row in prices["510300"]["prices"]] == days
    assert [row["close"] for row in prices["510300"]["prices"]] == list(raw.values())


def test_spot_checkpoint_rejects_wrong_day_and_recovers(tmp_path, monkeypatch):
    valid = daily.pd.DataFrame([{"fund_code": "510300", "date": "2026-12-01", "close": "4.200",
                                 "price_provider": "sina", "price_endpoint": "fund_etf_hist_sina",
                                 "series_price_basis": "unadjusted"}])
    stale = valid.assign(date="2026-11-30")
    stale.to_parquet(tmp_path / "510300.parquet")
    transport = daily.RequestBudget(None, None, False)
    monkeypatch.setattr(daily, "fetch_sina", lambda *args: (valid, None))
    got = daily.collect_spot(tmp_path, ["510300"], "2026-12-01", transport, 0)
    assert got["date"].tolist() == ["2026-12-01"]
    assert list((tmp_path / "rejected").glob("*/510300.parquet"))
    for bad in (valid.assign(fund_code="159529"), valid.assign(close="-1"),
                valid.assign(series_price_basis="qfq"), daily.pd.concat([valid, valid])):
        with pytest.raises(ValueError):
            daily.validate_spot(bad, "510300", "2026-12-01")
    with pytest.raises(daily.SourceNotReady):
        daily.validate_spot(stale, "510300", "2026-12-01")


def test_reviewed_correction_preserves_prior_version():
    day = "2026-11-30"
    symbol = "510300.SH"
    old = {"symbol": symbol, "url": "old", "sha256": "old-hash", "kind": "cash",
           "effective_date": day, "cash_per_share": "0.1"}
    evidence = {"url": "new", "sha256": "new-hash"}
    notice = {"url": "new", "date": "2026-12-01", "title": "收益分配更正公告"}
    decision = {"replacement_sha256": "new-hash", "supersedes_url": "old",
                "supersedes_sha256": "old-hash", "kind": "cash", "operation": "REPLACE",
                "review_note": "逐项复核旧公告与更正金额"}
    events = [old]
    text = "除息日2026年11月30日，每份基金份额派发0.2元"
    with pytest.raises(ValueError, match="unresolved"):
        daily.resolve_correction(events, symbol, notice, evidence, text, [day], None)
    result = daily.resolve_correction(events, symbol, notice, evidence, text, [day], decision)
    assert result["prior_event"] == old
    assert events[0]["cash_per_share"] == "0.2"
    events = [old]
    result = daily.resolve_correction(events, symbol, notice, evidence, "取消2026年11月30日分红",
                                      [day], {**decision, "operation": "WITHDRAW"})
    assert result["prior_event"] == old and not events


def test_launcher_retries_only_transient_failures_for_active_date(tmp_path):
    from src.research import etf_watchlist_scheduler as scheduler

    def at(hour, minute):
        return datetime(2026, 12, 2, hour, minute, tzinfo=daily.SHANGHAI)

    def transient(target):
        return {"status": "FAILED", "failure_class": "SOURCE_NOT_READY"}

    def blocked(target):
        return {"status": "FAILED", "failure_class": "NON_RETRYABLE"}

    assert scheduler.poll(at(20, 29), tmp_path, transient)["target"] == "2026-12-01"
    assert scheduler.poll(at(20, 30), tmp_path, transient)["slot"] == "2030"
    assert scheduler.poll(at(20, 30), tmp_path, transient)["status"] == "WAITING"
    assert scheduler.poll(at(21, 0), tmp_path, blocked)["slot"] == "2100"
    assert scheduler.poll(at(21, 30), tmp_path, transient)["status"] == "RETRY_SKIPPED"

    retry = tmp_path / "all-retries"
    for hour, minute in ((20, 30), (21, 0), (21, 30)):
        assert scheduler.poll(at(hour, minute), retry, transient)["status"] == "FAILED"
    assert len(list((retry / "scheduler/2026-12-02").glob("*.json"))) == 3


def test_spot_checkpoint_missing_verified_file_is_terminal(tmp_path):
    daily.atomic_json(tmp_path / "510300.json", {"code": "510300"})
    with pytest.raises(ValueError, match="checkpoint data missing"):
        daily.collect_spot(tmp_path, ["510300"], "2026-12-01", None, 0)


def test_expired_calendar_reports_stale_without_inventing_target(tmp_path):
    calendar = daily.SessionCalendar.load(daily.CALENDAR)
    at = datetime.combine(calendar.end + timedelta(days=1), datetime.min.time(), daily.SHANGHAI)
    result = daily.report_status(tmp_path, calendar, at)
    assert result["stale"] and not result["calendar_covered"]
    assert result["expected_trade_date"] is None
    with pytest.raises(ValueError, match="outside calendar"):
        daily.session_plan(calendar, at.date(), daily.BASE_DATE, at)


def test_latest_only_after_sleep_and_weekend(tmp_path):
    from src.research import etf_watchlist_scheduler as scheduler

    seen = []

    def run(target):
        seen.append(str(target))
        return {"status": "FAILED", "failure_class": "SOURCE_NOT_READY"}

    for day, hour in [(7, 21), (11, 21), (13, 9)]:
        scheduler.poll(datetime(2026, 12, day, hour, 47, tzinfo=daily.SHANGHAI), tmp_path, run)
    assert seen == ["2026-12-07", "2026-12-11", "2026-12-11"]
    status = daily.delivery.health(tmp_path, None, daily.SessionCalendar.load(daily.CALENDAR),
                                   datetime(2026, 12, 13, 10, tzinfo=daily.SHANGHAI))
    assert status["missed_dates"] == [f"2026-12-{day:02}" for day in range(7, 11)]
    assert not (tmp_path / "scheduler/2026-12-08").exists()


def test_price_approval_binds_evidence(tmp_path):
    old = {"ETF": {"2026-12-09": 1}}
    observed = {"ETF": {"2026-12-09": 2}}
    args = (tmp_path, tmp_path / "parent", old, observed, ["2026-12-09"])
    with pytest.raises(ValueError, match="requires review"):
        daily.delivery.check_revisions(*args, "ledger")
    issue, = daily.delivery.open_reviews(tmp_path)
    review = dict(id=issue["id"], reviewer="test", reason="verified correction", decision="ACCEPT")
    with pytest.raises(ValueError, match="requires review"):
        daily.delivery.check_revisions(*args, "changed", review, replay=True)
    assert old != observed
    daily.delivery.check_revisions(*args, "ledger", review)
    assert old == observed
