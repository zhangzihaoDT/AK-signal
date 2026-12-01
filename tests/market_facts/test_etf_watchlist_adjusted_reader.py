import hashlib
import json
from datetime import date
from decimal import Decimal

import pytest

from src.market_facts.etf_adjusted import (
    read_watchlist_adjusted_batch,
    read_watchlist_adjusted_manifest,
)


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_candidate(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    target = date(2026, 11, 27)
    calendar = tmp_path / "sessions.csv"
    calendar.write_text(
        "trade_date\n2026-11-26\n2026-11-27\n",
        encoding="utf-8",
    )
    prices = tmp_path / "prices" / "510300.SH.adjusted.csv"
    prices.parent.mkdir()
    prices.write_text(
        "trade_date,close,adjusted_close_unrounded,raw_close,scale_exact,"
        "offset_exact,price_basis,adjustment_method\n"
        "2026-11-26,1.001,1.001,1.002,1,0,adjusted_etf_close,qfq\n"
        "2026-11-27,1.003,1.003,1.003,1,0,adjusted_etf_close,qfq\n",
        encoding="utf-8",
    )
    spec = {
        "symbol": "510300",
        "provider_symbol": "510300.SH",
        "exchange": "SSE",
        "currency": "CNY",
        "series_mode": "etf",
        "price_basis": "adjusted_etf_close",
        "adjustment_method": "qfq",
        "source": "tencent_raw_day+aksignal_affine_engine",
        "source_endpoint": "newfqkline_get",
        "target_date": target.isoformat(),
        "anchor_date": target.isoformat(),
        "point_in_time_verified": False,
        "validation_scope": "close_only",
        "quality_status": "ACCEPTED",
        "corporate_action_history_complete": True,
        "corporate_action_status": "CONFIRMED_NO_ACTION",
        "source_window_start": "2026-11-26",
        "source_window_end": target.isoformat(),
        "raw_capture": {"field": "day"},
        "listing_date": "2012-05-28",
        "listing_date_verified": True,
        "prices_csv": "prices/510300.SH.adjusted.csv",
        "prices_sha256": _sha(prices),
        "first_trade_date": "2026-11-26",
        "last_trade_date": target.isoformat(),
        "trade_days": 2,
        "applied_actions": [],
        "reasons": [],
    }
    audit_file = tmp_path / "evidence_audit.json"
    evidence_hashes = {"events_sha256": "a" * 64, "coverage_sha256": "b" * 64}
    audit_file.write_text(json.dumps({
        "status": "CORPORATE_ACTION_EVIDENCE_VERIFIED", "target": target.isoformat(),
        **evidence_hashes,
    }), encoding="utf-8")
    manifest = {
        "quality": {"status": "WATCHLIST_ACCEPTED_WITH_DECLARED_LIMITATIONS"},
        "corporate_action_store": evidence_hashes,
        "evidence_audit": {"file": audit_file.name, "sha256": _sha(audit_file)},
        "pipeline_version": "1.1",
        "collection_version": "p3.3a-watchlist-1.1",
        "dataset": "etf_watchlist_adjusted_price",
        "as_of": target.isoformat(),
        "completed_through": target.isoformat(),
        "adjustment_engine": {
            "anchor_date": target.isoformat(),
            "quote_tick": "0.001",
            "rounding": "ROUND_HALF_UP",
        },
        "calendar": {
            "csv": "sessions.csv",
            "csv_sha256": _sha(calendar),
            "start": "2026-11-26",
            "end": target.isoformat(),
        },
        "instruments": [spec],
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path, target, prices


def test_watchlist_candidate_reader_checks_identity_files_anchor_and_quote(tmp_path):
    path, target, _ = make_candidate(tmp_path)

    manifest, series = read_watchlist_adjusted_batch(path, target, {"510300"})

    assert manifest["instruments"][0]["provider_symbol"] == "510300.SH"
    assert manifest["manifest_sha256"] == _sha(path)
    assert series["510300"]["quality_status"] == "ACCEPTED"
    assert [row["close"] for row in series["510300"]["prices"]] == [
        Decimal("1.001"), Decimal("1.003"),
    ]
    assert series["510300"]["prices"][-1]["close"] == series["510300"]["prices"][-1]["raw_close"]


def test_watchlist_reader_rejects_missing_codes_and_wrong_target(tmp_path):
    path, target, _ = make_candidate(tmp_path)

    with pytest.raises(ValueError, match="missing requested"):
        read_watchlist_adjusted_manifest(path, target, {"510300", "159900"})
    with pytest.raises(ValueError, match="target mismatch"):
        read_watchlist_adjusted_manifest(path, date(2026, 11, 30), {"510300"})


def test_watchlist_reader_rejects_digest_mismatch_and_unanchored_close(tmp_path):
    path, target, prices = make_candidate(tmp_path)
    prices.write_text(prices.read_text().replace("2026-11-27,1.003", "2026-11-27,1.004"))
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        read_watchlist_adjusted_manifest(path, target, {"510300"})

    path, target, prices = make_candidate(tmp_path / "bad-anchor")
    prices.write_text(prices.read_text().replace(
        "2026-11-27,1.003,1.003,1.003", "2026-11-27,1.003,1.003,1.004"
    ))
    manifest = json.loads(path.read_text())
    manifest["instruments"][0]["prices_sha256"] = _sha(prices)
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="anchor differs"):
        read_watchlist_adjusted_batch(path, target, {"510300"})


def test_watchlist_reader_rejects_unaccepted_quality(tmp_path):
    path, target, _ = make_candidate(tmp_path)
    manifest = json.loads(path.read_text())
    manifest["instruments"][0]["quality_status"] = "ACTION_UNRESOLVED"
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="quality is not accepted"):
        read_watchlist_adjusted_manifest(path, target, {"510300"})


def test_watchlist_rejects_missing_manifest_and_damaged_evidence_receipt(tmp_path):
    path, target, _ = make_candidate(tmp_path)
    (tmp_path / "evidence_audit.json").write_text("{}")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        read_watchlist_adjusted_batch(path, target)
    path.unlink()
    with pytest.raises(FileNotFoundError):
        read_watchlist_adjusted_batch(path, target)
