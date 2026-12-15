import hashlib
import json
from datetime import date
from pathlib import Path

import pytest

from src.market_facts.etf_adjusted import check_coverage, ensure_coverage
from src.market_facts.etf_adjusted.lifecycle import coverage

TARGET = "2026-12-14"
LISTING = "2026-12-01"
SESSIONS = ["2026-12-01", "2026-12-02", "2026-12-14"]
CLOSES = {
    "2026-12-01": "1.000",
    "2026-12-02": "1.001",
    "2026-12-14": "1.002",
}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_asset(directory: Path, *, source_start: str, dates: list[str]):
    directory.mkdir(parents=True, exist_ok=True)
    calendar = directory / "sessions.csv"
    calendar.write_text(
        "trade_date\n" + "\n".join(SESSIONS) + "\n", encoding="utf-8"
    )
    prices = directory / "prices" / "510300.SH.adjusted.csv"
    prices.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "trade_date,close,adjusted_close_unrounded,raw_close,scale_exact,"
        "offset_exact,price_basis,adjustment_method"
    ]
    for day in dates:
        close = CLOSES[day]
        lines.append(
            f"{day},{close},{close},{close},1,0,adjusted_etf_close,qfq"
        )
    prices.write_text("\n".join(lines) + "\n", encoding="utf-8")
    target = date.fromisoformat(TARGET)
    spec = {
        "symbol": "510300",
        "provider_symbol": "510300.SH",
        "exchange": "SSE",
        "name": "ETF",
        "currency": "CNY",
        "series_mode": "etf",
        "price_basis": "adjusted_etf_close",
        "adjustment_method": "qfq",
        "source": "tencent_raw_day+aksignal_affine_engine",
        "source_endpoint": "newfqkline_get",
        "target_date": TARGET,
        "anchor_date": TARGET,
        "point_in_time_verified": False,
        "validation_scope": "close_only",
        "quality_status": "ACCEPTED",
        "corporate_action_history_complete": True,
        "corporate_action_status": "CONFIRMED_NO_ACTION",
        "source_window_start": source_start,
        "source_window_end": TARGET,
        "raw_capture": {"field": "day"},
        "listing_date": LISTING,
        "listing_date_verified": True,
        "prices_csv": "prices/510300.SH.adjusted.csv",
        "prices_sha256": _sha(prices),
        "first_trade_date": dates[0],
        "last_trade_date": dates[-1],
        "trade_days": len(dates),
        "applied_actions": [],
        "reasons": [],
    }
    evidence_hashes = {"events_sha256": "a" * 64, "coverage_sha256": "b" * 64}
    audit = directory / "evidence_audit.json"
    audit.write_text(json.dumps({
        "status": "CORPORATE_ACTION_EVIDENCE_VERIFIED",
        "target": TARGET,
        **evidence_hashes,
    }), encoding="utf-8")
    manifest = {
        "dataset": "etf_watchlist_adjusted_price",
        "pipeline_version": "1.1",
        "collection_version": "p3.3a-watchlist-1.1",
        "as_of": TARGET,
        "completed_through": TARGET,
        "quality": {"status": "WATCHLIST_ACCEPTED_WITH_DECLARED_LIMITATIONS"},
        "corporate_action_store": evidence_hashes,
        "evidence_audit": {"file": audit.name, "sha256": _sha(audit)},
        "adjustment_engine": {
            "anchor_date": TARGET,
            "quote_tick": "0.001",
            "rounding": "ROUND_HALF_UP",
        },
        "calendar": {
            "csv": "sessions.csv",
            "csv_sha256": _sha(calendar),
            "start": SESSIONS[0],
            "end": TARGET,
        },
        "instruments": [spec],
    }
    manifest_path = directory / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return manifest_path


def _root_with_latest_asset(tmp_path: Path) -> Path:
    state = (
        tmp_path / "data/sources/etf_adjusted/v1.1/watchlist_daily_750k"
    )
    version = state / "versions" / "20261214-test"
    _write_asset(version / "asset", source_start="2026-12-02",
                 dates=["2026-12-02", "2026-12-14"])
    (state / "latest").symlink_to(Path("versions") / version.name)
    return tmp_path


def _add_full_candidate(tmp_path: Path) -> Path:
    candidate = (
        tmp_path / "data/sources/etf_adjusted/v1.1/full_history_candidates"
        "/20261214/510300"
    )
    _write_asset(candidate, source_start=LISTING, dates=SESSIONS)
    return candidate


def test_check_coverage_is_read_only_and_classifies_actions(tmp_path):
    root = _root_with_latest_asset(tmp_path)
    before = {
        str(path.relative_to(root)): _sha(path)
        for path in root.rglob("*") if path.is_file()
    }

    covered = check_coverage("510300", start="2026-12-02", end=TARGET, root=root)
    assert covered["read_only"] is True
    assert covered["status"] == "COVERED"
    item = covered["results"][0]
    assert item["covered"] is True
    assert item["action"] == "NONE"
    assert item["source"]["kind"] == "published_latest"
    assert item["source"]["published"] is True

    truncated = check_coverage("510300", start=LISTING, end=TARGET, root=root)
    assert truncated["status"] == "ACTION_REQUIRED"
    item = truncated["results"][0]
    assert item["status"] == "INCOMPLETE"
    assert item["action"] == "FILL_HISTORY"
    assert item["gaps"]["missing_start"] is True

    plan = ensure_coverage("510300", start=LISTING, end=TARGET, root=root,
                           execute=False)
    assert plan["status"] == "PLAN_ONLY"
    assert plan["executed"] is False
    assert plan["published"] is False
    assert plan["results"][0]["status"] == "PLANNED"
    declared = check_coverage(
        {"symbols": ["510300"], "start": "2026-12-02", "end": TARGET},
        root=root,
    )
    assert declared["status"] == "COVERED"
    dry = ensure_coverage("510300", start=LISTING, end=TARGET, root=root,
                          dry_run=True)
    assert dry["status"] == "PLAN_ONLY" and dry["executed"] is False

    after = {
        str(path.relative_to(root)): _sha(path)
        for path in root.rglob("*") if path.is_file()
    }
    assert after == before


def test_accepted_full_history_candidate_satisfies_declared_need(tmp_path):
    root = _root_with_latest_asset(tmp_path)
    _add_full_candidate(tmp_path)
    result = check_coverage("510300", root=root)
    assert result["status"] == "COVERED"
    item = result["results"][0]
    assert item["source"]["kind"] == "accepted_full_history_candidate"
    assert item["source"]["published"] is False
    tail = check_coverage("510300", start="2026-12-02", end=TARGET, root=root)
    assert tail["results"][0]["source"]["kind"] == "published_latest"
    assert tail["results"][0]["source"]["published"] is True
    ensured = ensure_coverage("510300", root=root)
    assert ensured["status"] == "COVERED"
    assert ensured["executed"] is False
    assert ensured["published"] is False


def test_ensure_coverage_produces_on_demand_without_publishing(tmp_path, monkeypatch):
    root = _root_with_latest_asset(tmp_path)
    latest_manifest = (
        root / "data/sources/etf_adjusted/v1.1/watchlist_daily_750k/latest/asset/manifest.json"
    )
    latest_before = _sha(latest_manifest)
    calls = []

    def fake_backfill(code, **kwargs):
        calls.append((code, kwargs))
        candidate = (
            root / "data/sources/etf_adjusted/v1.1/full_history_candidates"
            "/20261214/510300"
        )
        _write_asset(candidate, source_start=LISTING, dates=SESSIONS)
        return {"status": "ACCEPTED", "code": code, "published": False}

    monkeypatch.setattr(coverage, "run_backfill", fake_backfill)
    result = ensure_coverage("510300", root=root, archive_dirs={"510300": tmp_path / "archive"})
    assert result["status"] == "ENSURED"
    assert result["published"] is False
    assert result["data_publishing"] == "NOT_PERFORMED"
    assert result["results"][0]["status"] == "ENSURED"
    assert result["results"][0]["published"] is False
    assert calls and calls[0][0] == "510300"
    assert calls[0][1]["target"] == TARGET
    assert calls[0][1]["archive_dir"] == tmp_path / "archive"
    assert _sha(latest_manifest) == latest_before


def test_ensure_coverage_fails_closed_when_production_fails(tmp_path, monkeypatch):
    root = _root_with_latest_asset(tmp_path)
    latest_manifest = (
        root / "data/sources/etf_adjusted/v1.1/watchlist_daily_750k/latest/asset/manifest.json"
    )
    latest_before = _sha(latest_manifest)

    def fail(*args, **kwargs):
        raise ValueError("annual report verification failed")

    monkeypatch.setattr(coverage, "run_backfill", fail)
    result = ensure_coverage("510300", root=root)
    assert result["status"] == "FAILED"
    assert result["published"] is False
    assert result["results"][0]["status"] == "FAILED"
    assert "annual report verification failed" in result["results"][0]["error"]
    assert _sha(latest_manifest) == latest_before


def test_check_coverage_unknown_symbol_is_unavailable(tmp_path):
    root = _root_with_latest_asset(tmp_path)
    result = check_coverage("999999", root=root)
    assert result["status"] == "UNAVAILABLE"
    assert result["results"][0]["action"] == "UNIDENTIFIED"


def test_coverage_rejects_invalid_requirement_dates(tmp_path):
    root = _root_with_latest_asset(tmp_path)
    with pytest.raises(ValueError):
        check_coverage("510300", start="2020-01-01", end="2019-01-01", root=root)
    item = check_coverage("510300", start="2020-01-01", end=TARGET, root=root)
    assert item["results"][0]["status"] == "INVALID_REQUIREMENT"
