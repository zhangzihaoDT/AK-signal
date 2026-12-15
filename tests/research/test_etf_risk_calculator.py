import hashlib
import json
import shutil
import subprocess
import sys
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import pytest

from src.research.etf_risk_calculator import (
    DEFAULT_LOOKBACK_YEARS,
    WATCHLIST_STATE,
    calculate_etf,
    normalize_etf_code,
)

ROOT = Path(__file__).resolve().parents[2]
DATES = [
    "2024-02-01", "2024-06-03", "2024-10-08", "2025-01-02", "2025-04-01",
    "2025-07-01", "2025-10-08", "2025-11-03", "2025-12-01", "2026-01-16",
]
VALUES = ["100", "120", "90", "110", "120", "100", "80", "130", "125", "135"]


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_asset_fixture(root: Path, *, symbol="510300", exchange="SSE",
                        provider_symbol="510300.SH", dates=None, values=None):
    dates = dates or DATES
    values = values or VALUES
    target = dates[-1]
    state = root / WATCHLIST_STATE
    version = state / "versions" / "20260116-fixture"
    asset = version / "asset"
    prices_dir = asset / "prices"
    prices_dir.mkdir(parents=True)
    calendar = asset / "sessions.csv"
    calendar.write_text("trade_date\n" + "\n".join(dates) + "\n", encoding="utf-8")

    prices = prices_dir / f"{provider_symbol}.adjusted.csv"
    lines = [
        "trade_date,close,adjusted_close_unrounded,raw_close,price_basis,adjustment_method"
    ]
    for trade_date, raw in zip(dates, values):
        close = Decimal(raw)
        unrounded = close
        quantized = unrounded.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        if close != quantized:
            raise AssertionError("fixture close must be quantized to 0.001")
        lines.append(
            f"{trade_date},{close:.3f},{unrounded},{close:.3f},adjusted_etf_close,qfq"
        )
    prices.write_text("\n".join(lines) + "\n", encoding="utf-8")

    events_sha = hashlib.sha256(b"fixture-events").hexdigest()
    coverage_sha = hashlib.sha256(b"fixture-coverage").hexdigest()
    evidence = asset / "evidence_audit.json"
    evidence.write_text(json.dumps({
        "status": "CORPORATE_ACTION_EVIDENCE_VERIFIED",
        "target": target,
        "events_sha256": events_sha,
        "coverage_sha256": coverage_sha,
    }), encoding="utf-8")

    manifest = {
        "dataset": "etf_watchlist_adjusted_price",
        "pipeline_version": "1.1",
        "collection_version": "p3.3a-watchlist-1.1",
        "as_of": target,
        "completed_through": target,
        "quality": {"status": "WATCHLIST_ACCEPTED_WITH_DECLARED_LIMITATIONS"},
        "evidence_audit": {
            "file": evidence.name,
            "sha256": _sha(evidence),
        },
        "corporate_action_store": {
            "events_sha256": events_sha,
            "coverage_sha256": coverage_sha,
        },
        "adjustment_engine": {
            "anchor_date": target,
            "quote_tick": "0.001",
            "rounding": "ROUND_HALF_UP",
        },
        "calendar": {
            "csv": calendar.name,
            "csv_sha256": _sha(calendar),
            "start": "2023-01-01",
            "end": target,
        },
        "instruments": [{
            "symbol": symbol,
            "provider_symbol": provider_symbol,
            "exchange": exchange,
            "name": "合成ETF",
            "series_mode": "etf",
            "currency": "CNY",
            "source": "tencent_raw_day+aksignal_affine_engine",
            "source_endpoint": "newfqkline_get",
            "price_basis": "adjusted_etf_close",
            "adjustment_method": "qfq",
            "listing_date": "2023-01-01",
            "listing_date_verified": True,
            "source_window_start": "2023-01-01",
            "point_in_time_verified": False,
            "validation_scope": "close_only",
            "target_date": target,
            "anchor_date": target,
            "source_window_end": target,
            "corporate_action_status": "CONFIRMED_NO_ACTION",
            "corporate_action_history_complete": True,
            "raw_capture": {"field": "day"},
            "quality_status": "ACCEPTED",
            "prices_csv": f"prices/{prices.name}",
            "prices_sha256": _sha(prices),
            "first_trade_date": dates[0],
            "last_trade_date": target,
            "trade_days": len(dates),
        }],
    }
    manifest_path = asset / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    release = {
        "version": "1.1",
        "status": "ACCEPTED",
        "trade_date": target,
        "source_version": "20260116-source-fixture",
        "files": {"asset/manifest.json": _sha(manifest_path)},
    }
    (version / "release.json").write_text(
        json.dumps(release, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    latest = state / "latest"
    latest.symlink_to(Path("versions") / version.name)
    return manifest_path, prices


def test_normalize_etf_code():
    assert normalize_etf_code("510300") == ("510300", None)
    assert normalize_etf_code(" 510300.sh ") == ("510300", "SH")
    assert normalize_etf_code("159915.SZ") == ("159915", "SZ")
    for value in ("51030", "510300.HK", "ABC", 510300):
        with pytest.raises(ValueError, match="invalid ETF code"):
            normalize_etf_code(value)


def test_calculate_etf_from_latest_asset_returns_profile_metrics(tmp_path):
    manifest_path, _ = write_asset_fixture(tmp_path)
    result = calculate_etf("510300", root=tmp_path)

    assert DEFAULT_LOOKBACK_YEARS == 2
    assert result["symbol"] == "510300"
    assert result["window_mode"] == "lookback"
    assert result["lookback_years"] == 2
    assert result["holding_period_trading_days"] == 40
    assert result["window_start"] == "2024-01-16"
    assert result["effective_window_start"] == "2024-02-01"
    assert result["effective_window_end"] == "2026-01-16"
    assert result["n_observations"] == 10
    assert result["metrics"]["max_drawdown"] == pytest.approx(1 / 3)
    assert result["metrics"]["longest_drawdown_duration_trading_days"] == 3
    assert result["metrics"]["down_day_ratio"] == pytest.approx(4 / 9)
    assert "time_under_water_ratio" not in result["metrics"]
    assert list(result["metrics"]) == [
        "max_drawdown",
        "down_day_ratio",
        "longest_drawdown_duration_trading_days",
        "rolling_holding_loss_ratio",
    ]
    assert result["metrics"]["rolling_holding_loss_ratio"] is None
    assert "rolling_holding_loss_ratio" in result["undefined_metrics"]
    assert result["details"]["holding_window_count"] == 0
    assert result["calculation_status"] == "OK"
    assert result["data_quality_status"] == "FULL"
    provenance = result["asset_provenance"]
    assert provenance["calculator"] == "ETF Risk Calculator"
    assert provenance["calculator_version"] == "1.3.0"
    assert provenance["asset_release_version"] == "20260116-fixture"
    assert provenance["asset_release_status"] == "ACCEPTED"
    assert provenance["asset_admission_kind"] == "published"
    assert provenance["asset_admission_status"] == "ACCEPTED"
    assert provenance["etf_name"] == "合成ETF"
    assert provenance["provider_symbol"] == "510300.SH"
    assert provenance["source_series_checked"] is True
    assert provenance["asset_manifest_sha256"] == _sha(manifest_path)
    assert provenance["asset_trade_date"] == "2026-01-16"


def test_suffix_as_of_explicit_manifest_and_full_history(tmp_path):
    manifest_path, _ = write_asset_fixture(tmp_path)
    suffixed = calculate_etf("510300.sh", root=tmp_path)
    assert suffixed["metrics"]["max_drawdown"] == pytest.approx(1 / 3)

    historical = calculate_etf("510300", root=tmp_path, as_of="2025-04-01")
    assert historical["requested_as_of"] == "2025-04-01"
    assert historical["as_of"] == "2025-04-01"
    assert historical["n_observations"] == 5
    assert historical["metrics"]["rolling_holding_loss_ratio"] is None

    full = calculate_etf(
        "510300", root=tmp_path, asset_manifest=manifest_path, lookback_years=None
    )
    assert full["window_mode"] == "full_history"
    assert full["lookback_years"] is None
    assert full["window_start"] == "2023-01-01"
    assert full["metrics"] == suffixed["metrics"]

    explicit = calculate_etf("510300", asset_manifest=manifest_path)
    assert explicit["metrics"]["max_drawdown"] == pytest.approx(1 / 3)
    assert explicit["asset_provenance"]["asset_release_version"] == "20260116-fixture"
    assert explicit["asset_provenance"]["asset_release_status"] == "ACCEPTED"

    with pytest.raises(ValueError, match="suffix mismatch"):
        calculate_etf("510300.SZ", root=tmp_path)
    with pytest.raises(ValueError, match="exceeds latest asset"):
        calculate_etf("510300", root=tmp_path, as_of="2026-01-17")
    with pytest.raises(TypeError):
        calculate_etf("510300", root=tmp_path, holding_days=2)


def test_coverage_errors_and_integrity_failures(tmp_path):
    with pytest.raises(ValueError, match="latest pointer"):
        calculate_etf("510300", root=tmp_path)

    manifest_path, prices = write_asset_fixture(tmp_path)
    with pytest.raises(ValueError, match="missing requested instruments"):
        calculate_etf("159915", root=tmp_path)

    original_release = (manifest_path.parent.parent / "release.json").read_bytes()
    release = json.loads(original_release)
    release["status"] = "REJECTED"
    (manifest_path.parent.parent / "release.json").write_text(
        json.dumps(release), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="not ACCEPTED"):
        calculate_etf("510300", root=tmp_path)
    (manifest_path.parent.parent / "release.json").write_bytes(original_release)

    release = json.loads(original_release)
    release["files"]["asset/manifest.json"] = "0" * 64
    (manifest_path.parent.parent / "release.json").write_text(
        json.dumps(release), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="manifest digest mismatch"):
        calculate_etf("510300", root=tmp_path)
    (manifest_path.parent.parent / "release.json").write_bytes(original_release)

    original_prices = prices.read_bytes()
    prices.write_bytes(original_prices + b"\n")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        calculate_etf("510300", root=tmp_path)
    prices.write_bytes(original_prices)


def test_explicit_candidate_manifest_requires_market_facts_acceptance_receipt(tmp_path):
    manifest_path, _ = write_asset_fixture(tmp_path)
    candidate_dir = (
        tmp_path / "data/sources/etf_adjusted/v1.1/full_history_candidates"
        / "20260116" / "510300"
    )
    candidate_dir.parent.mkdir(parents=True)
    manifest_path.parent.rename(candidate_dir)

    with pytest.raises(ValueError, match="acceptance receipt missing"):
        calculate_etf(
            "510300",
            root=tmp_path,
            asset_manifest=candidate_dir / "manifest.json",
        )


def test_default_single_code_selects_coverage_admitted_candidate(tmp_path, monkeypatch):
    latest_manifest, _ = write_asset_fixture(tmp_path)
    candidate_dir = (
        tmp_path / "data/sources/etf_adjusted/v1.1/full_history_candidates"
        / "20260116" / "510300"
    )
    candidate_dir.parent.mkdir(parents=True)
    shutil.copytree(latest_manifest.parent, candidate_dir)
    manifest_path = candidate_dir / "manifest.json"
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
            "directory": str(candidate_dir.relative_to(tmp_path)),
            "manifest": str(manifest_path.relative_to(tmp_path)),
            "manifest_sha256": _sha(manifest_path),
            "prices_sha256": spec["prices_sha256"],
            "evidence_audit_sha256": evidence["sha256"],
        },
        "latest_untouched": {
            "manifest_sha256": "a" * 64,
            "manifest_sha256_after": "a" * 64,
        },
    }
    (candidate_dir / "acceptance_receipt.json").write_text(
        json.dumps(receipt), encoding="utf-8"
    )

    def candidate_covers(code, *, root):
        assert code == "510300"
        return {"results": [{
            "covered": True,
            "source": {
                "kind": "accepted_full_history_candidate",
                "published": False,
                "manifest": str(manifest_path.relative_to(root)),
            },
        }]}

    monkeypatch.setattr(
        "src.research.etf_risk_calculator.check_coverage", candidate_covers
    )
    result = calculate_etf("510300", root=tmp_path)
    assert result["asset_provenance"]["asset_admission_kind"] == "candidate"
    assert result["asset_provenance"]["asset_manifest"] == str(
        manifest_path.relative_to(tmp_path)
    )


def test_full_history_fails_when_coverage_check_is_incomplete(tmp_path, monkeypatch):
    write_asset_fixture(tmp_path)
    monkeypatch.setattr(
        "src.research.etf_risk_calculator.check_coverage",
        lambda code, *, root: {"results": [{
            "covered": False,
            "source": {"published": True},
            "gaps": {"missing_start": True},
        }]},
    )
    with pytest.raises(ValueError, match="full-history coverage insufficient"):
        calculate_etf("510300", root=tmp_path, lookback_years=None)


def test_hplr_40d_for_etf_code(tmp_path):
    from datetime import date, timedelta

    base = date(2024, 2, 1)
    dates = [(base + timedelta(days=index)).isoformat() for index in range(44)]
    values = ["100"] * 44
    values[40:44] = ["90", "110", "100", "95"]
    manifest_path, _ = write_asset_fixture(tmp_path, dates=dates, values=values)
    result = calculate_etf(
        "510300", root=tmp_path, asset_manifest=manifest_path, lookback_years=None
    )
    assert result["holding_period_trading_days"] == 40
    assert result["details"]["holding_window_count"] == 4
    assert result["details"]["loss_window_count"] == 2
    assert result["metrics"]["rolling_holding_loss_ratio"] == 0.5
    assert result["undefined_metrics"] == []


def test_cli_accepts_code_and_returns_json(tmp_path):
    manifest_path, _ = write_asset_fixture(tmp_path)
    output = tmp_path / "result.json"
    subprocess.run(
        [
            sys.executable,
            str(ROOT / ".agents/skills/etf-risk-calculator/scripts/calculate.py"),
            "--code", "510300",
            "--asset-manifest", str(manifest_path),
            "--output", str(output),
        ],
        check=True,
    )
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["profile_version"] == "ETF Risk Profile V1.3"
    assert result["algorithm_version"] == "1.3.0"
    assert result["holding_period_trading_days"] == 40
    assert result["metrics"]["max_drawdown"] == pytest.approx(1 / 3)

    failed = subprocess.run(
        [
            sys.executable,
            str(ROOT / ".agents/skills/etf-risk-calculator/scripts/calculate.py"),
            "--code", "not-a-code",
        ],
        capture_output=True,
        text=True,
    )
    assert failed.returncode == 2
    assert "invalid ETF code" in failed.stderr
