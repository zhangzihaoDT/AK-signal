"""Delivery verification after the static catalog retirement (V2.1.1).

The daily production path must not write any Git-tracked file: delivery is
proved against the published release and ``latest`` pointer only.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.common import watchlist_runtime
from src.common.watchlist_runtime import STATE_PATH
from src.research import etf_watchlist_delivery as delivery

ROOT = Path(__file__).resolve().parents[2]
SHANGHAI = delivery.SHANGHAI


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _calendar():
    return SimpleNamespace(
        start=date(2026, 12, 1),
        end=date(2026, 12, 31),
        days=[date(2026, 12, 18)],
        closes={"2026-12-18": "2026-12-18T15:00:00+08:00"},
    )


def _version(state: Path, name="20261218-sample", day="2026-12-18") -> Path:
    version = state / "versions" / name
    version.mkdir(parents=True)
    report = version / "etf_volume_watch.html"
    report.write_text(f"<title>75万手 ETF 均线观察 · {day}</title>", encoding="utf-8")
    (version / "release.json").write_text(json.dumps({
        "version": "1.1",
        "status": "ACCEPTED",
        "trade_date": day,
        "files": {report.name: _sha(report)},
    }), encoding="utf-8")
    (state / "latest").symlink_to(Path("versions") / name)
    (state / "scheduler").mkdir(parents=True, exist_ok=True)
    (state / "scheduler/enabled.json").write_text(json.dumps({"from": "2026-12-01"}))
    return version


@pytest.fixture()
def state(tmp_path, monkeypatch):
    root = (tmp_path / "delivery").resolve()
    state = root / STATE_PATH
    state.mkdir(parents=True)
    monkeypatch.setattr(watchlist_runtime, "PRODUCTION", tmp_path / "protected")
    monkeypatch.setattr(watchlist_runtime, "RUNTIME", tmp_path / "runtime")
    monkeypatch.setattr(delivery, "PATHS", watchlist_runtime.Layout(root, root))
    return root, state


def test_complete_records_release_checks_without_writing_tracked_files(state):
    root, state = state
    version = _version(state)
    record_path = delivery.evidence(state, version)
    record_path.parent.mkdir(parents=True)
    record_path.write_text(json.dumps({
        "catalog_sha256": "retired", "catalog_synced_at": "retired",
    }))
    tracked = root / "dashboards/index.html"
    tracked.parent.mkdir()
    tracked.write_text("static homepage must not be touched", encoding="utf-8")
    before = {
        path.relative_to(root) for path in root.rglob("*")
        if path.is_file() and not path.is_relative_to(state)
    }

    record = delivery.complete(state, version, switched=True)

    assert record["delivery_status"] == "DELIVERED"
    assert record["report_sha256"] == _sha(version / "etf_volume_watch.html")
    assert record["release_sha256"] == _sha(version / "release.json")
    assert "catalog_sha256" not in record and "catalog_synced_at" not in record
    after = {
        path.relative_to(root) for path in root.rglob("*")
        if path.is_file() and not path.is_relative_to(state)
    }
    assert after == before
    assert tracked.read_text() == "static homepage must not be touched"


def test_verify_published_requires_latest_and_intact_report(state):
    _, state = state
    version = _version(state)
    report = version / "etf_volume_watch.html"
    original = report.read_text(encoding="utf-8")
    checks = delivery.verify_published(state, version)
    assert checks["report_sha256"] == _sha(report)

    report.write_text("tampered", encoding="utf-8")
    with pytest.raises(ValueError, match="digest"):
        delivery.verify_published(state, version)
    report.write_text(original, encoding="utf-8")

    other = state / "versions/other"
    other.mkdir()
    (state / "latest").unlink()
    (state / "latest").symlink_to("versions/other")
    with pytest.raises(ValueError, match="latest"):
        delivery.verify_published(state, version)


def test_health_requires_the_verified_delivery_surface(state):
    _, state = state
    version = _version(state)
    delivery.complete(state, version, switched=True)
    clock = datetime(2026, 12, 18, 22, 0, tzinfo=SHANGHAI)

    health = delivery.health(state, version, _calendar(), clock)
    assert health["delivery_verified"] is True
    assert health["current_delivered"] is True
    assert health["overdue"] is False

    (version / "etf_volume_watch.html").write_text("tampered", encoding="utf-8")
    health = delivery.health(state, version, _calendar(), clock)
    assert health["delivery_verified"] is False
    assert health["current_delivered"] is False
    assert health["overdue"] is True


def test_watchlist_production_has_no_static_dashboard_dependency():
    for name in (
        "etf_watchlist_daily.py",
        "etf_watchlist_delivery.py",
        "etf_watchlist_scheduler.py",
    ):
        source = (ROOT / "src/research" / name).read_text(encoding="utf-8")
        assert "dashboards" not in source
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "dashboards-index" not in makefile
    assert not (ROOT / "dashboards").exists()
