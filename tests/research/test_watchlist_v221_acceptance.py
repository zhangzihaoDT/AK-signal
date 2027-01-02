"""AKsignal V2.2.1 离线验收。在仓库根目录运行 python -m pytest -q <本文件路径>。

所有状态均写入临时目录。手动失败走 daily.execute，行情入口替换为合成异常。
自动投递仅记录回调，不启动生产进程。测试不访问 DSH，也不修改正式数据。
"""

from datetime import date, datetime
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch

from src.common.batch_release import atomic_json
from src.common.watchlist_runtime import STATE_PATH
from src.research import etf_watchlist_daily as daily
from src.research import etf_watchlist_delivery as delivery
from src.research import etf_watchlist_progress as progress
from src.research import etf_watchlist_scheduler as scheduler


def local(stamp):
    return datetime.fromisoformat(stamp + "+08:00")


class TestV221Acceptance(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        calendar = self.root / "config/market_calendars/XSHG.json"
        calendar.parent.mkdir(parents=True)
        copyfile(daily.CALENDAR, calendar)
        self.state = self.root / STATE_PATH
        self.state.mkdir(parents=True)
        self.calls = []

    def record_call(self, target):
        self.calls.append(target)
        return {"status": "FAILED", "failure_class": "SOURCE_NOT_READY"}

    def manual_failure(self, failure, delay=0):
        clock = local("2027-01-04T20:25:00")
        args = SimpleNamespace(
            date=clock.date(), manual=True, scheduled=True, publish=True,
            publish_version=None, status=False, dry_run=False, rollback=False,
            offline=True, replay=None, review_from=None, max_requests=0,
        )
        error = ValueError("synthetic validation failure")
        if failure == "SOURCE_NOT_READY":
            error = daily.ProbeWait({
                "status": "WAIT", "ready": 0, "sample_size": 6,
                "retry_after_seconds": delay, "label": "synthetic wait",
            })
        with (
            patch.object(daily, "bootstrap", return_value=self.state / "versions/fixture"),
            patch.object(daily, "run_version", side_effect=error) as source,
            patch.object(daily, "point_latest") as publish,
        ):
            receipt = scheduler.poll(
                clock, self.state, lambda _: daily.execute(args, clock, state=self.state),
                manual_target=clock.date(),
            )
        source.assert_called_once()
        publish.assert_not_called()
        self.assertEqual(receipt["failure_class"], failure)
        self.assertEqual(receipt["attempt_kind"], "MANUAL")
        self.assertTrue(receipt["manual_required"])
        self.assertEqual(receipt["network_requests_budgeted"], 0)
        return receipt

    def check_blocked(self, stamp="2027-01-04T21:05:00"):
        when = local(stamp)
        before = progress.project(self.root, when)
        result = scheduler.poll(when, self.state, self.record_call)
        after = progress.project(self.root, when)
        self.assertEqual(
            self.calls, [],
            f"{stamp} UI={before['phase']} scheduler={result.get('attempt_kind')} "
            f"status={result.get('status')}",
        )
        for view in (before, after):
            self.assertEqual(view["phase"], "MANUAL_REQUIRED", result.get("status"))
            self.assertTrue(view["manual_required"])
            self.assertIsNone(view["next_check_at"])

    def test_open_honors_manual_retry_after(self):
        receipt = self.manual_failure("SOURCE_NOT_READY", delay=3600)
        self.assertEqual(receipt["next_retry_at"], "2027-01-04T21:25:00+08:00")
        self.check_blocked("2027-01-04T20:30:00")

    def test_open_honors_manual_cooldown(self):
        receipt = self.manual_failure("SOURCE_NOT_READY")
        self.assertEqual(receipt["next_retry_at"], "2027-01-04T20:55:00+08:00")
        self.check_blocked("2027-01-04T20:30:00")

    def test_open_honors_manual_non_retryable(self):
        self.manual_failure("NON_RETRYABLE")
        self.check_blocked("2027-01-04T20:30:00")

    def test_manual_only_cannot_seed_later_slot_even_after_cooldown(self):
        self.manual_failure("SOURCE_NOT_READY")
        self.check_blocked()

    def test_only_current_remains(self):
        atomic_json(self.state / "scheduler/current.json", {
            "target": "2027-01-04", "slot": "2030", "status": "RUNNING",
        })
        self.check_blocked()

    def test_only_slotless_receipt_remains(self):
        atomic_json(self.state / "scheduler/2027-01-04/orphan.json", {
            "target": "2027-01-04", "status": "RUNNING",
        })
        self.check_blocked()

    def test_only_last_run_remains(self):
        atomic_json(self.state / "last_run.json", {
            "target": "2027-01-04", "status": "FAILED", "failure_class": "NON_RETRYABLE",
            "attempt": {"scheduled": True, "manual": True},
        })
        self.check_blocked()

    def check_initial(self, stamp, target):
        when = local(stamp)
        self.assertEqual(progress.project(self.root, when)["phase"], "WAITING_FIRST")
        result = scheduler.poll(when, self.state, self.record_call)
        self.assertEqual(self.calls, [date.fromisoformat(target)])
        self.assertEqual(result["target"], target)
        self.assertEqual(result["attempt_kind"], "INITIAL")
        self.assertEqual(scheduler._retry_count(self.state, target), 0)
        self.assertEqual(delivery.read(self.state / "scheduler/pending.json")["target"], target)

    def test_missed_evening_can_start_next_morning(self):
        self.check_initial("2026-12-31T08:40:00", "2026-12-30")

    def test_year_end_can_start_next_calendar_morning(self):
        self.check_initial("2027-01-01T08:40:00", "2026-12-31")

    def test_previous_target_pending_does_not_block_new_open(self):
        scheduler.poll(local("2026-12-31T20:30:00"), self.state, self.record_call)
        self.assertEqual(self.calls, [date(2026, 12, 31)])
        self.calls.clear()
        self.check_initial("2027-01-04T20:30:00", "2027-01-04")


if __name__ == "__main__":
    main()
