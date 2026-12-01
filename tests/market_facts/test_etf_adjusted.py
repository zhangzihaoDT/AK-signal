import hashlib
import json
from datetime import date
from decimal import Decimal

import pytest

from src.market_facts.etf_adjusted import (
    adjusted_manifest_path, read_adjusted_closes, read_adjusted_manifest,
)


TARGET = date(2026, 11, 30)


def make_batch(tmp_path):
    path = adjusted_manifest_path(tmp_path, TARGET)
    path.parent.mkdir(parents=True)
    calendar = path.parent / "sessions.csv"
    calendar.write_text("trade_date\n2024-12-02\n2026-11-30\n")
    prices = path.parent / "510300.SH.qfq.csv"
    prices.write_text("trade_date,close,series_price_basis,adjustment_method\n"
                      "2024-12-02,1.0,adjusted_etf_close,qfq\n"
                      "2026-11-30,1.2,adjusted_etf_close,qfq\n")
    digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    manifest = {
        "pipeline_version": "1.0", "as_of": str(TARGET), "completed_through": str(TARGET),
        "calendar": {"version": "fixture", "authority": "synthetic", "csv_sha256": digest(calendar)},
        "instruments": [{
            "symbol": "510300", "provider_symbol": "510300.SH", "exchange": "SSE",
            "currency": "CNY", "series_mode": "etf", "price_basis": "adjusted_etf_close",
            "adjustment_method": "qfq", "source": "longbridge", "source_adjustment": "ForwardAdjust",
            "source_endpoint": "fixture", "calendar_csv": calendar.name,
            "calendar_end": str(TARGET), "prices_csv": prices.name, "prices_sha256": digest(prices),
            "point_in_time_verified": False, "price_basis_verified": False,
        }],
    }
    path.write_text(json.dumps(manifest))
    return path, manifest


def test_exact_date_and_read_only_series(tmp_path):
    path, _ = make_batch(tmp_path)
    assert path.parent.name == "20261130"
    assert read_adjusted_closes(path, TARGET, "510300") == (
        (date(2024, 12, 2), Decimal("1.0")), (TARGET, Decimal("1.2")),
    )
    assert not read_adjusted_manifest(path, TARGET)["instruments"][0]["point_in_time_verified"]
    assert read_adjusted_manifest(path, TARGET, {"159680"})["instruments"] == []
    with pytest.raises(KeyError):
        read_adjusted_closes(path, TARGET, "159680")
    with pytest.raises(ValueError, match="target date mismatch"):
        read_adjusted_manifest(path, date(2026, 11, 27))


@pytest.mark.parametrize("filename", ["sessions.csv", "510300.SH.qfq.csv"])
def test_modified_file_is_rejected(tmp_path, filename):
    path, _ = make_batch(tmp_path)
    with (path.parent / filename).open("a") as stream:
        stream.write("tampered\n")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        read_adjusted_manifest(path, TARGET)


def test_no_unadjusted_fallback_or_bad_identity(tmp_path):
    path, manifest = make_batch(tmp_path)
    item = manifest["instruments"][0]
    item["price_basis"] = "unadjusted_close"
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="price basis"):
        read_adjusted_manifest(path, TARGET)
    item["price_basis"] = "adjusted_etf_close"
    item["provider_symbol"] = "510300.SZ"
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="identity"):
        read_adjusted_manifest(path, TARGET)


def test_paths_cannot_escape_batch(tmp_path):
    path, manifest = make_batch(tmp_path)
    manifest["instruments"][0]["prices_csv"] = "../outside.csv"
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="escapes batch"):
        read_adjusted_manifest(path, TARGET)
