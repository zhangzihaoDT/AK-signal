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
    manifest_path = _write_asset(
        version / "asset", source_start="2026-12-02",
        dates=["2026-12-02", "2026-12-14"],
    )
    (version / "release.json").write_text(json.dumps({
        "status": "ACCEPTED",
        "trade_date": TARGET,
        "files": {"asset/manifest.json": _sha(manifest_path)},
    }), encoding="utf-8")
    (state / "latest").symlink_to(Path("versions") / version.name)
    return tmp_path


def _write_candidate_receipt(root: Path, candidate: Path):
    manifest_path = candidate / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    spec = manifest["instruments"][0]
    evidence = manifest["evidence_audit"]
    receipt = {
        "status": "ACCEPTED",
        "code": spec["symbol"],
        "symbol": spec["provider_symbol"],
        "source_window_start": spec["source_window_start"],
        "source_window_end": spec["source_window_end"],
        "price_basis": spec["price_basis"],
        "adjustment_method": spec["adjustment_method"],
        "corporate_action_status": spec["corporate_action_status"],
        "price_rows": spec["trade_days"],
        "first_trade_date": spec["first_trade_date"],
        "last_trade_date": spec["last_trade_date"],
        "full_history_status": "COMPLETE",
        "corporate_action_history_coverage": "PASS",
        "unexplained_missing_sessions": 0,
        "unexplained_adjustment_differences": 0,
        "candidate": {
            "directory": str(candidate.relative_to(root)),
            "manifest": str(manifest_path.relative_to(root)),
            "manifest_sha256": _sha(manifest_path),
            "prices_sha256": spec["prices_sha256"],
            "evidence_audit_sha256": evidence["sha256"],
        },
        "latest_untouched": {
            "manifest_sha256": "c" * 64,
            "manifest_sha256_after": "c" * 64,
        },
    }
    (candidate / "acceptance_receipt.json").write_text(
        json.dumps(receipt), encoding="utf-8"
    )


def _add_full_candidate(tmp_path: Path) -> Path:
    candidate = (
        tmp_path / "data/sources/etf_adjusted/v1.1/full_history_candidates"
        "/20261214/510300"
    )
    _write_asset(candidate, source_start=LISTING, dates=SESSIONS)
    _write_candidate_receipt(tmp_path, candidate)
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


@pytest.mark.parametrize(
    "failure",
    ["missing_receipt", "rejected_receipt", "incomplete_receipt",
     "manifest_digest", "prices_digest", "evidence_digest", "stale_receipt"],
)
def test_candidate_admission_fails_closed_for_bad_or_stale_receipts(tmp_path, failure):
    root = _root_with_latest_asset(tmp_path)
    candidate = _add_full_candidate(root)
    receipt_path = candidate / "acceptance_receipt.json"
    if failure == "missing_receipt":
        receipt_path.unlink()
    else:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        if failure == "rejected_receipt":
            receipt["status"] = "REJECTED"
        elif failure == "incomplete_receipt":
            receipt["full_history_status"] = "INCOMPLETE"
        elif failure == "manifest_digest":
            receipt["candidate"]["manifest_sha256"] = "0" * 64
        elif failure == "stale_receipt":
            (candidate / "manifest.json").write_text(
                (candidate / "manifest.json").read_text(encoding="utf-8") + "\n",
                encoding="utf-8",
            )
        elif failure == "prices_digest":
            receipt["candidate"]["prices_sha256"] = "0" * 64
        elif failure == "evidence_digest":
            receipt["candidate"]["evidence_audit_sha256"] = "0" * 64
        receipt_path.write_text(json.dumps(receipt), encoding="utf-8")

    result = check_coverage("510300", root=root)
    item = result["results"][0]
    assert item["covered"] is False
    assert item["status"] in {"INVALID", "INCOMPLETE"}
    assert any(not row["valid"] for row in item["candidates"])


def _rewrite_candidate_prices(candidate: Path, *, remove_day: str,
                              with_suspension: bool = False):
    manifest_path = candidate / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    spec = manifest["instruments"][0]
    prices_path = candidate / spec["prices_csv"]
    lines = prices_path.read_text(encoding="utf-8").splitlines()
    rows = [line for line in lines[1:] if not line.startswith(remove_day + ",")]
    prices_path.write_text("\n".join([lines[0], *rows]) + "\n", encoding="utf-8")
    spec["prices_sha256"] = _sha(prices_path)
    spec["trade_days"] = len(rows)
    if with_suspension:
        spec["quality_status"] = "ACCEPTED_OFFICIAL_SUSPENSION"
        spec["missing_trade_dates"] = [remove_day]
        spec["suspension_evidence"] = [{
            "code": spec["symbol"],
            "suspension_date": remove_day,
            "scope": "FULL_SESSION",
            "status": "OFFICIAL_FULL_DAY_SUSPENSION",
            "document_sha256": "d" * 64,
            "url": "https://example.invalid/suspension.pdf",
        }]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    receipt_path = candidate / "acceptance_receipt.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["candidate"]["manifest_sha256"] = _sha(manifest_path)
    receipt["candidate"]["prices_sha256"] = spec["prices_sha256"]
    receipt["price_rows"] = spec["trade_days"]
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")


def test_coverage_rejects_missing_price_inside_calendar_window(tmp_path):
    root = _root_with_latest_asset(tmp_path)
    candidate = _add_full_candidate(root)
    _rewrite_candidate_prices(candidate, remove_day="2026-12-02")

    result = check_coverage(
        "510300", start=LISTING, end=TARGET, root=root
    )
    assert result["results"][0]["covered"] is False
    assert any(
        "unexplained missing trading sessions" in row.get("error", "")
        for row in result["results"][0]["candidates"]
    )


def test_coverage_accepts_calendar_gap_with_bound_official_suspension_evidence(tmp_path):
    root = _root_with_latest_asset(tmp_path)
    candidate = _add_full_candidate(root)
    _rewrite_candidate_prices(
        candidate, remove_day="2026-12-02", with_suspension=True
    )

    result = check_coverage(
        "510300", start=LISTING, end=TARGET, root=root
    )
    item = result["results"][0]
    assert item["covered"] is True
    assert item["source"]["suspended_sessions"] == 1


@pytest.mark.parametrize(
    ("start", "end"),
    [("2026-12-06", TARGET), ("2026-12-02", "2026-12-13")],
)
def test_coverage_accepts_non_trading_window_boundaries(tmp_path, start, end):
    root = _root_with_latest_asset(tmp_path)
    _add_full_candidate(root)

    result = check_coverage("510300", start=start, end=end, root=root)
    assert result["results"][0]["covered"] is True


def test_coverage_rejects_calendar_that_does_not_span_requested_history(tmp_path):
    root = _root_with_latest_asset(tmp_path)
    candidate = _add_full_candidate(root)
    manifest_path = candidate / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["calendar"]["start"] = "2026-12-02"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    receipt_path = candidate / "acceptance_receipt.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["candidate"]["manifest_sha256"] = _sha(manifest_path)
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")

    result = check_coverage(
        "510300", start=LISTING, end=TARGET, root=root
    )
    assert result["results"][0]["covered"] is False
    assert any(
        "trading calendar does not cover" in row.get("error", "")
        for row in result["results"][0]["candidates"]
    )


def test_published_latest_requires_accepted_release_and_manifest_digest(tmp_path):
    root = _root_with_latest_asset(tmp_path)
    release_path = (
        root / "data/sources/etf_adjusted/v1.1/watchlist_daily_750k"
        / "versions/20261214-test/release.json"
    )
    release = json.loads(release_path.read_text(encoding="utf-8"))
    release["files"]["asset/manifest.json"] = "0" * 64
    release_path.write_text(json.dumps(release), encoding="utf-8")

    result = check_coverage(
        "510300", start="2026-12-02", end=TARGET, root=root
    )
    assert result["results"][0]["covered"] is False
    assert any(
        "manifest digest mismatch" in row.get("error", "")
        for row in result["results"][0]["candidates"]
    )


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
        _write_candidate_receipt(root, candidate)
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

    candidate = (
        root / "data/sources/etf_adjusted/v1.1/full_history_candidates"
        / "20261214/510300"
    )

    def fail_after_manifest(code, **kwargs):
        _write_asset(candidate, source_start=LISTING, dates=SESSIONS)
        raise ValueError("annual report verification failed")

    monkeypatch.setattr(coverage, "run_backfill", fail_after_manifest)
    result = ensure_coverage("510300", root=root)
    assert result["status"] == "FAILED"
    assert result["published"] is False
    assert result["results"][0]["status"] == "FAILED"
    assert "annual report verification failed" in result["results"][0]["error"]
    assert _sha(latest_manifest) == latest_before
    after = check_coverage("510300", start=LISTING, end=TARGET, root=root)
    assert after["results"][0]["covered"] is False
    assert any(
        "acceptance receipt missing" in row.get("error", "")
        for row in after["results"][0]["candidates"]
    )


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
