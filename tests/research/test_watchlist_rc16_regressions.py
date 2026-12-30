"""AKsignal #16, d47dcf6 — offline regression tests for P1.

Run in the AK-signal checkout with the project's test environment:
    .venv-verify/bin/python -m pytest -q /path/to/test_watchlist_rc16_regressions.py

All state is under a temporary physical directory. No runtime activation or network.
The three tests describe the desired behavior and fail on the original candidate.
"""

from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from src.common.batch_release import atomic_json
from src.common.watchlist_runtime import STATE_PATH
from src.research import etf_watchlist_daily as daily
from src.research import etf_watchlist_delivery as delivery
from src.research import etf_watchlist_progress as progress
from src.research import etf_watchlist_scheduler as scheduler


DAY = date(2026, 12, 29)
PREVIOUS = date(2026, 12, 28)


def sh(stamp):
    return datetime.fromisoformat(stamp + "+08:00")


class TestWatchlistRc16(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.state = self.root / STATE_PATH
        self.state.mkdir(parents=True)
        calendar = self.root / "config/market_calendars/XSHG.json"
        calendar.parent.mkdir(parents=True)
        copyfile(daily.CALENDAR, calendar)
        self.calls = []

    def poll_waiting(self, stamp, manual_target=None):
        """Use real scheduler + daily receipts. Replace acquisition with a probe wait."""
        at = sh(stamp)

        def run(target):
            self.calls.append((target, manual_target is not None))
            # The RC launches the manual child with --publish --scheduled --manual.
            args = SimpleNamespace(
                date=target, manual=manual_target is not None, scheduled=True,
                publish=True, publish_version=None, status=False, dry_run=False,
                rollback=False, offline=False, replay=None, review_from=None, max_requests=0,
            )
            wait = daily.ProbeWait({
                "label": "新浪抽查 0/6 · 等待", "status": "WAIT", "ready": 0, "sample_size": 6,
            })
            with (
                patch.object(daily, "bootstrap", return_value=self.state / "versions/fixture"),
                patch.object(daily, "run_version", side_effect=wait),
                patch.object(daily, "point_latest", side_effect=AssertionError("unexpected publish")),
                patch.object(daily.requests.Session, "request", side_effect=AssertionError("network")),
            ):
                return daily.execute(args, at, state=self.state)

        return scheduler.poll(at, self.state, run, manual_target=manual_target)

    def test_verified_delivery_shows_delivered_on_web(self):
        """Use the real delivery verifier, with a relative latest link and a dated report."""
        version = self.state / "versions/20261229-1234567890abcdef"
        version.mkdir(parents=True)
        body = f"<html><title>75万手 ETF 均线观察 · {DAY}</title></html>".encode()
        (version / delivery.REPORT).write_bytes(body)
        atomic_json(version / "release.json", {
            "status": "ACCEPTED", "trade_date": str(DAY),
            "files": {delivery.REPORT: sha256(body).hexdigest()},
        })
        (self.state / "latest").symlink_to(version.relative_to(self.state))
        receipt = delivery._complete(self.state, version, switched=True)
        self.assertEqual(receipt["delivery_status"], "DELIVERED")
        verified = delivery.verify_published(self.state, daily.release_path(self.state))
        self.assertEqual(receipt["report_sha256"], verified["report_sha256"])
        atomic_json(self.state / "last_run.json", {
            "target": str(DAY), "status": "PUBLISHED",
            "attempt": {"stages": [{"stage": s} for s in ("sina", "tencent", "official", "delivery")]},
        })
        atomic_json(self.state / "scheduler" / str(DAY) / "20261229-203005.json", {
            "slot": "2030", "target": str(DAY), "status": "PUBLISHED",
        })
        at = sh("2026-12-29T21:20:00")
        view = progress.project(self.root, at)
        self.assertEqual(view["phase"], "DELIVERED")
        self.assertIn("已交付", progress.label(view))
        self.assertFalse(view["manual_required"])
        # A fix must keep digest validation.
        (version / delivery.REPORT).write_bytes(body + b"changed")
        self.assertNotEqual(progress.project(self.root, at)["phase"], "DELIVERED")

    def test_manual_other_day_preserves_all_scheduled_retries(self):
        """A manual previous-day failure must not replace the active day's retry context."""
        opened = self.poll_waiting("2026-12-29T20:30:09")
        self.assertEqual(opened["failure_class"], "SOURCE_NOT_READY")
        manual = self.poll_waiting("2026-12-29T20:45:00", PREVIOUS)
        self.assertEqual(manual["slot"], "manual")
        self.assertEqual(manual["failure_class"], "SOURCE_NOT_READY")
        pending = delivery.read(self.state / "scheduler/pending.json")
        self.assertEqual(pending["target"], str(DAY))
        attempts = [self.poll_waiting(t) for t in (
            "2026-12-29T21:05:07", "2026-12-29T21:35:04",
            "2026-12-29T22:30:02", "2026-12-30T08:40:10",
        )]
        self.assertEqual([v.get("failure_class", v["status"]) for v in attempts],
                         ["SOURCE_NOT_READY"] * 4)
        self.assertEqual(self.calls, [(DAY, False), (PREVIOUS, True)] + [(DAY, False)] * 4)
        self.assertEqual([v["slot"] for v in attempts], ["2105", "2135", "2230", "0840"])

    def test_manual_only_does_not_authorize_automatic_retries(self):
        """There was no 20:30 DSH attempt. One manual retry cannot start the chain."""
        manual = self.poll_waiting("2026-12-29T20:45:00", DAY)
        self.assertEqual(manual["slot"], "manual")
        self.assertEqual(manual["failure_class"], "SOURCE_NOT_READY")
        later = self.poll_waiting("2026-12-29T21:35:00")
        self.assertEqual(self.calls, [(DAY, True)], later.get("status"))
        self.assertEqual(later["status"], "NO_INITIAL_ATTEMPT")
