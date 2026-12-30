from datetime import date, datetime
import json
from pathlib import Path
import shutil

from src.common.watchlist_runtime import STATE_PATH
from src.market_facts.calendar import SessionCalendar
from src.research import etf_watchlist_daily as daily
from src.research import etf_watchlist_delivery as delivery
from src.research import etf_watchlist_progress as progress
from src.research import etf_watchlist_schedule as schedule
from src.research import etf_watchlist_scheduler as scheduler

ROOT = Path(__file__).resolve().parents[2]
SH = daily.SHANGHAI


def at(day, hour, minute):
    return datetime(2026, 12, day, hour, minute, tzinfo=SH)


def transient(target):
    return {"status": "FAILED", "failure_class": "SOURCE_NOT_READY"}


def test_schedule_slots_follow_the_agreed_shanghai_times_and_late_window():
    calendar = SessionCalendar.load(daily.CALENDAR)
    target = date(2026, 12, 11)
    slots = schedule.slots_for(calendar, target)
    assert [slot.name for slot in slots] == ["2030", "2105", "2135", "2230", "0840"]
    assert [slot.scheduled_at.strftime("%m-%d %H:%M") for slot in slots] == [
        "12-11 20:30", "12-11 21:05", "12-11 21:35", "12-11 22:30", "12-12 08:40",
    ]
    assert schedule.slot_at(calendar, at(11, 20, 30)).name == "2030"
    assert schedule.slot_at(calendar, at(11, 20, 40)).name == "2030"
    assert schedule.slot_at(calendar, at(11, 20, 41)) is None
    assert schedule.slot_at(calendar, at(11, 21, 10)).name == "2105"
    assert schedule.slot_at(calendar, at(11, 21, 30)) is None
    saturday = schedule.slot_at(calendar, at(12, 8, 45))
    assert saturday.name == "0840" and saturday.target == target
    assert schedule.slot_at(calendar, at(13, 8, 45)) is None
    assert schedule.next_slot(
        calendar, target, after=at(11, 20, 31), not_before=at(11, 21, 0),
    ).name == "2105"
    assert schedule.next_slot(calendar, target, after=at(11, 23, 0)).name == "0840"
    assert schedule.next_slot(
        calendar, target, after=at(11, 23, 0), attempted={"2030", "2105", "2135", "2230"},
    ).name == "0840"
    assert schedule.next_slot(
        calendar, target, after=at(12, 9, 0),
        attempted={"2030", "2105", "2135", "2230", "0840"},
    ) is None


def test_scheduler_retry_requires_original_open_and_keeps_same_target(tmp_path):
    calls = []

    def run(target):
        calls.append(str(target))
        return transient(target)

    no_open = scheduler.poll(at(2, 21, 5), tmp_path, run)
    assert no_open["status"] == "NO_INITIAL_ATTEMPT"
    assert calls == []

    opened = scheduler.poll(at(2, 20, 30), tmp_path, run)
    assert opened["status"] == "FAILED" and opened["slot"] == "2030"
    assert opened["next_check_at"] == "2026-12-02T21:05:00+08:00"
    assert calls == ["2026-12-02"]
    assert json.loads((tmp_path / "scheduler/pending.json").read_text())["target"] == "2026-12-02"
    assert scheduler.poll(at(2, 20, 30), tmp_path, run)["status"] == "ALREADY_ATTEMPTED"
    assert len(calls) == 1
    assert scheduler.poll(at(2, 21, 0), tmp_path, run)["status"] == "WAITING"
    assert scheduler.poll(at(2, 21, 5), tmp_path, run)["slot"] == "2105"
    assert calls == ["2026-12-02", "2026-12-02"]
    assert scheduler.poll(at(2, 21, 36), tmp_path, run)["next_check_at"] == (
        "2026-12-02T22:30:00+08:00"
    )
    assert scheduler.poll(at(2, 22, 30), tmp_path, run)["next_check_at"] == (
        "2026-12-03T08:40:00+08:00"
    )
    morning = scheduler.poll(at(3, 8, 40), tmp_path, run)
    assert morning["slot"] == "0840" and morning["target"] == "2026-12-02"
    assert morning["manual_required"] is True and morning["next_check_at"] is None
    assert len(calls) == 5
    # The next trading day has no open attempt yet: an old pending target must
    # never be retried as if it were the new day's task.
    assert scheduler.poll(at(3, 21, 5), tmp_path, run)["status"] == "NO_INITIAL_ATTEMPT"
    assert len(calls) == 5


def test_scheduler_cooldown_is_anchored_to_slot_time_not_late_seconds(tmp_path):
    calls = []

    def run(target):
        calls.append(str(target))
        return transient(target)

    first = scheduler.poll(
        datetime(2026, 12, 2, 20, 30, 9, 800000, tzinfo=SH), tmp_path, run,
    )
    assert first["slot"] == "2030"
    # 30 minutes from the slot (21:00), not from the late poll timestamp (21:00:09.8).
    assert first["next_retry_at"] == "2026-12-02T21:00:00+08:00"
    second = scheduler.poll(
        datetime(2026, 12, 2, 21, 5, 7, 500000, tzinfo=SH), tmp_path, run,
    )
    assert second["slot"] == "2105"
    assert second["next_retry_at"] == "2026-12-02T21:35:00+08:00"
    assert second["next_check_at"] == "2026-12-02T21:35:00+08:00"
    third = scheduler.poll(
        datetime(2026, 12, 2, 21, 35, 0, 100000, tzinfo=SH), tmp_path, run,
    )
    assert third["slot"] == "2135"
    assert calls == ["2026-12-02", "2026-12-02", "2026-12-02"]


def test_scheduler_retry_after_still_extends_the_slot_cooldown(tmp_path):
    state = tmp_path

    def throttled(target):
        return {"status": "FAILED", "failure_class": "SOURCE_NOT_READY",
                "retry_after_seconds": 3600}

    opened = scheduler.poll(at(2, 20, 30), state, throttled)
    assert opened["next_retry_at"] == "2026-12-02T21:30:00+08:00"
    assert opened["next_check_at"] == "2026-12-02T21:35:00+08:00"


def test_manual_poll_uses_explicit_target_outside_scheduled_window(tmp_path):
    calls = []

    def run(target):
        calls.append(str(target))
        return transient(target)

    when = datetime(2026, 12, 3, 21, 50, tzinfo=SH)
    # The active trading date is 12-03, but the explicit manual target is 12-02.
    result = scheduler.poll(when, tmp_path, run, manual_target=date(2026, 12, 2))
    assert calls == ["2026-12-02"]
    assert result["slot"] == "manual" and result["manual"] is True
    assert result["target"] == "2026-12-02"
    assert result["status"] == "FAILED"
    # A plain scheduled call at the same time still observes the fixed window.
    assert scheduler.poll(when, tmp_path, run)["reason"] == "OUTSIDE_SCHEDULED_WINDOW"
    assert calls == ["2026-12-02"]
    assert any(path.name.endswith(".json") and "manual" in path.name
               for path in (tmp_path / "scheduler/2026-12-02").glob("*.json"))


def test_manual_poll_rejects_invalid_target_and_keeps_publish_protections(tmp_path):
    calls = []

    def run(target):
        calls.append(str(target))
        return transient(target)

    when = datetime(2026, 12, 3, 21, 50, tzinfo=SH)
    assert scheduler.poll(when, tmp_path / "a", run,
                          manual_target=date(2026, 12, 6))["status"] == "INVALID_TARGET"
    assert scheduler.poll(when, tmp_path / "a", run,
                          manual_target=date(2026, 12, 4))["status"] == "INVALID_TARGET"
    assert calls == []

    held = tmp_path / "held"
    held.mkdir()
    (held / "rollback.json").write_text('{"version": "previous"}', encoding="utf-8")
    assert scheduler.poll(when, held, run, manual_target=date(2026, 12, 2))["status"] == "ROLLBACK_HOLD"
    assert calls == []

    locked = tmp_path / "locked"
    with daily.lock_state(locked / "scheduler"):
        try:
            scheduler.poll(when, locked, run, manual_target=date(2026, 12, 2))
        except BlockingIOError:
            pass
        else:
            raise AssertionError("manual poll did not take the scheduler run lock")
    assert calls == []


def test_scheduler_retry_slot_needs_pending_target_binding(tmp_path):
    calls = []
    scheduler.poll(at(2, 20, 30), tmp_path,
                   lambda target: calls.append(str(target)) or transient(target))
    (tmp_path / "scheduler/pending.json").unlink()
    blocked = scheduler.poll(at(2, 21, 5), tmp_path,
                             lambda target: calls.append("unexpected") or transient(target))
    assert blocked["status"] == "TARGET_MISMATCH"
    assert calls == ["2026-12-02"]


def test_scheduler_nonretryable_is_not_retried_and_marks_manual(tmp_path):
    calls = []

    def blocked(target):
        calls.append(target)
        return {"status": "FAILED", "failure_class": "NON_RETRYABLE"}

    opened = scheduler.poll(at(2, 20, 30), tmp_path, blocked)
    assert opened["manual_required"] is True and opened["next_check_at"] is None
    assert scheduler.poll(at(2, 21, 5), tmp_path, blocked)["status"] == "RETRY_SKIPPED"
    assert len(calls) == 1
    # The 22:30 wake-up still records the single overdue alert, without running.
    assert scheduler.poll(at(2, 22, 30), tmp_path, blocked)["status"] == "RETRY_SKIPPED"
    assert (tmp_path / "scheduler/alerts/2026-12-02.json").exists()


def test_scheduler_delivered_target_exits_with_zero_calls(tmp_path, monkeypatch):
    version = tmp_path / "versions/20261202-0000000000000000"
    version.mkdir(parents=True)
    (tmp_path / "latest").symlink_to("versions/20261202-0000000000000000")
    (tmp_path / "delivery").mkdir()
    (delivery.evidence(tmp_path, version)).write_text(json.dumps({
        "trade_date": "2026-12-02", "delivery_status": "DELIVERED",
        "version": version.name,
    }))
    monkeypatch.setattr(delivery, "verify_published", lambda *args: {"report_sha256": "ok"})

    def unexpected(target):
        raise AssertionError("delivered target must not call daily again")

    assert scheduler.poll(at(2, 21, 5), tmp_path, unexpected)["status"] == "WAITING"
    assert scheduler.poll(at(2, 22, 30), tmp_path, unexpected)["status"] == "WAITING"
    assert scheduler.poll(
        at(3, 12, 0), tmp_path, unexpected, manual_target=date(2026, 12, 2),
    )["status"] == "WAITING"
    assert not (tmp_path / "scheduler/pending.json").exists()


def test_manual_poll_still_refuses_open_price_review(tmp_path):
    state = tmp_path / "review"
    (state / "issues").mkdir(parents=True)
    (state / "issues/issue-1.json").write_text(json.dumps({
        "id": "issue-1", "status": "OPEN", "changes": [{"symbol": "510300.SH"}],
    }), encoding="utf-8")

    def unexpected(target):
        raise AssertionError("review-blocked manual rerun must not call daily")

    result = scheduler.poll(
        datetime(2026, 12, 3, 21, 50, tzinfo=SH), state, unexpected,
        manual_target=date(2026, 12, 2),
    )
    assert result["status"] == "WAITING_REVIEW"


def _progress_root(tmp_path):
    calendar_dir = tmp_path / "config/market_calendars"
    calendar_dir.mkdir(parents=True)
    shutil.copyfile(ROOT / "config/market_calendars/XSHG.json", calendar_dir / "XSHG.json")
    state = tmp_path / STATE_PATH
    (state / "latest").mkdir(parents=True)
    (state / "latest/release.json").write_text(
        json.dumps({"status": "ACCEPTED", "trade_date": "2026-12-28"})
    )
    return tmp_path, state


def _probe_wait_state(state):
    (state / "scheduler/2026-12-29").mkdir(parents=True)
    (state / "scheduler/2026-12-29/20261229-203000.json").write_text(json.dumps({
        "slot": "2030", "target": "2026-12-29",
    }))
    (state / "scheduler/pending.json").write_text(json.dumps({
        "target": "2026-12-29", "attempted_slots": ["2030"],
        "next_retry_at": "2026-12-29T21:00:00+08:00",
        "next_check_at": "2026-12-29T21:05:00+08:00", "manual_required": False,
    }))
    (state / "last_run.json").write_text(json.dumps({
        "target": "2026-12-29", "status": "FAILED", "failure_class": "SOURCE_NOT_READY",
        "failure_reason": "SINA_PROBE_WAIT",
        "probe": {"status": "WAIT", "ready": 0, "sample_size": 6,
                  "label": "新浪抽查 0/6 · 等待"},
        "attempt": {"stages": [
            {"stage": "start"}, {"stage": "sina_probe"}, {"stage": "finished"},
        ]},
    }))


def test_progress_shows_probe_wait_next_check_and_previous_formal_date(tmp_path):
    root, state = _progress_root(tmp_path)
    _probe_wait_state(state)
    view = progress.project(root, at(29, 20, 36))
    assert view["phase"] == "WAITING_SOURCE"
    assert view["data_trade_date"] == "2026-12-28"
    assert view["target_trade_date"] == "2026-12-29"
    assert view["probe"] == {"ready": 0, "total": 6, "label": "新浪抽查 0/6 · 等待"}
    assert view["tencent_official_checked"] is False
    assert view["next_check_at"] == "2026-12-29T21:05:00+08:00"
    assert view["manual_required"] is False
    text = progress.label(view)
    assert text.startswith("正式数据 12/28 · 目标 12/29 · 新浪抽查 0/6")
    assert "腾讯及公告尚未检查" in text
    assert "下次检查 12-29 21:05" in text


def test_progress_marks_manual_when_no_dsh_slot_remains(tmp_path):
    root, state = _progress_root(tmp_path)
    _probe_wait_state(state)
    view = progress.project(root, at(30, 9, 0))
    assert view["target_trade_date"] == "2026-12-29"
    assert view["target_trade_date"] == "2026-12-29"
    assert view["phase"] == "MANUAL_REQUIRED"
    assert view["manual_required"] is True
    assert view["next_check_at"] is None
    assert "待人工处理" in progress.label(view)


def test_progress_shows_delivered_after_matching_verified_release(tmp_path, monkeypatch):
    root, state = _progress_root(tmp_path)
    version = state / "versions/20261229-0000000000000000"
    version.mkdir(parents=True)
    (version / "release.json").write_text(
        json.dumps({"status": "ACCEPTED", "trade_date": "2026-12-29"})
    )
    shutil.rmtree(state / "latest")
    (state / "latest").symlink_to("versions/20261229-0000000000000000")
    monkeypatch.setattr(delivery, "verify_published", lambda *args: {"report_sha256": "ok"})
    view = progress.project(root, at(29, 22, 0))
    assert view["phase"] == "DELIVERED"
    assert view["manual_required"] is False
    assert "已交付" in progress.label(view)
