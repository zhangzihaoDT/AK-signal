import json
from pathlib import Path

from scripts.exploration import etf_risk_calculator_report as report


def _fake_result(code, name, lookback_years):
    return {
        "symbol": code,
        "profile_version": "ETF Risk Profile V1.3",
        "algorithm_version": "1.3.0",
        "as_of": "2026-12-14",
        "price_basis": "adjusted_etf_close",
        "adjustment_method": "qfq",
        "source": "fixture_source",
        "source_endpoint": "fixture_endpoint",
        "calculation_status": "OK",
        "data_quality_status": "FULL",
        "data_quality_flags": ["POINT_IN_TIME_UNVERIFIED"],
        "undefined_metrics": [],
        "warnings": ["point-in-time provenance not verified"],
        "window_start": "2024-12-14" if lookback_years else "2012-05-28",
        "window_end": "2026-12-14",
        "effective_window_start": "2024-12-16",
        "effective_window_end": "2026-12-14",
        "n_observations": 484,
        "holding_period_trading_days": 40,
        "metrics": {
            "max_drawdown": {1: 0.1, 2: 0.2, None: 0.3}[lookback_years],
            "down_day_ratio": 0.45,
            "longest_drawdown_duration_trading_days": 10,
            "rolling_holding_loss_ratio": 0.2,
        },
        "details": {
            "max_drawdown_peak_date": "2026-01-01",
            "max_drawdown_trough_date": "2026-02-01",
            "drawdown_episode_count": 2,
            "longest_drawdown_peak_date": "2026-01-01",
            "longest_drawdown_recovery_date": None,
            "longest_drawdown_duration_calendar_days": 20,
            "longest_drawdown_ongoing": True,
            "return_observations": 483,
            "down_observations": 217,
            "holding_window_count": 424,
            "loss_window_count": 85,
        },
        "asset_provenance": {
            "calculator_version": "1.3.0",
            "asset_trade_date": "2026-12-14",
            "asset_release_version": "20261214-fixture",
            "asset_manifest_sha256": "a" * 64,
            "asset_manifest": "data/sources/etf_adjusted/v1.1/watchlist_daily_750k/latest/asset/manifest.json",
            "asset_admission_kind": "published",
            "asset_admission_status": "ACCEPTED",
            "etf_name": name,
            "provider_symbol": f"{code}.SH",
        },
    }


def test_build_payload_with_three_windows_and_render_page(tmp_path, monkeypatch):
    state = tmp_path / report.WATCHLIST_STATE
    version = state / "versions" / "20261214-fixture"
    asset = version / "asset"
    asset.mkdir(parents=True)
    manifest = {
        "as_of": "2026-12-14",
        "instruments": [{"symbol": "510300"}, {"symbol": "588000"}],
    }
    (asset / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (state / "latest").symlink_to(Path("versions") / version.name)
    seen = []

    def fake_calculator(codes, **kwargs):
        seen.append((codes, kwargs))
        names = {"510300": "300ETF", "588000": "科创50</script>"}
        return [
            _fake_result(code, names[code], kwargs["lookback_years"])
            for code in reversed(sorted(names))
        ]

    monkeypatch.setattr(report, "calculate_etfs", fake_calculator)
    payload = report.build_payload(tmp_path)

    assert [window["id"] for window in payload["windows"]] == ["1y", "2y", "listing"]
    assert [window["lookbackYears"] for window in payload["windows"]] == [1, 2, None]
    assert payload["defaultWindow"] == "2y"
    assert payload["hplrHorizonDays"] == 40
    assert payload["profileVersion"] == "ETF Risk Profile V1.3"
    assert payload["operatorVersion"] == "1.3.0"
    assert payload["asOf"] == "2026-12-14"
    assert [call[1]["lookback_years"] for call in seen] == [1, 2, None]
    for window in payload["windows"]:
        assert [item["code"] for item in window["etfs"]] == ["510300", "588000"]
    assert payload["windows"][0]["etfs"][0]["metrics"]["max_drawdown"] == 0.1
    assert payload["windows"][1]["etfs"][0]["metrics"]["max_drawdown"] == 0.2
    assert payload["windows"][2]["etfs"][0]["metrics"]["max_drawdown"] == 0.3

    html = report.render(payload)
    assert '<meta name="data-date" content="2026-12-14">' in html
    assert "<title>ETF 风险计算器 · 2026-12-14</title>" in html
    assert "<\\/script>" in html
    assert "510300" in html and "588000" in html
    assert "ETF Risk Profile V1.3" in html
    assert "HPLR-40D" in html
    assert "HPLR-60D" not in html
    assert "Longest Drawdown Duration" in html
    assert "LDD" in html
    assert "MDD Duration" not in html
    assert "回撤时间占比" not in html
    assert "时间占比" not in html
    assert "holdingDays" not in html
    assert "近1年" in html and "近2年" in html and "全部可用历史" in html
    assert "上市以来" not in html
    assert "完整覆盖" in html and "上市不足" in html and "历史受限" in html
    assert "行情缺失" in html and "尚未核验" in html
    assert "数据覆盖状态" in html
    assert "数据质量状态" not in html
    assert 'data-window="1y"' in html
    assert 'data-window="2y"' in html
    assert 'data-window="listing"' in html
    assert "code-input" in html
    assert "risk-table-body" in html
    assert "https://" not in html
    assert "http://" not in html


def test_build_payload_overlays_only_coverage_admitted_candidates(tmp_path, monkeypatch):
    state = tmp_path / report.WATCHLIST_STATE
    version = state / "versions" / "20261214-fixture"
    asset = version / "asset"
    asset.mkdir(parents=True)
    codes = ["159611", "510300"]
    (asset / "manifest.json").write_text(json.dumps({
        "as_of": "2026-12-14",
        "instruments": [{"symbol": code} for code in codes],
    }), encoding="utf-8")
    (state / "latest").symlink_to(Path("versions") / version.name)

    candidate_manifest = (
        tmp_path / "data/sources/etf_adjusted/v1.1/full_history_candidates"
        / "20261214/159611/manifest.json"
    )
    candidate_manifest.parent.mkdir(parents=True)
    candidate_manifest.write_text("{}", encoding="utf-8")
    coverage_calls = []
    calculator_calls = []

    def fake_coverage(code, *, root):
        coverage_calls.append(code)
        return {"results": [{
            "covered": True,
            "source": {
                "kind": "accepted_full_history_candidate",
                "published": False,
                "manifest": str(candidate_manifest.relative_to(root)),
            },
        }]}

    def fake_calculator(requested, **kwargs):
        return [
            _fake_result(code, code, kwargs["lookback_years"])
            for code in reversed(codes)
        ]

    def fake_calculate_etf(code, **kwargs):
        calculator_calls.append((code, kwargs["lookback_years"]))
        result = _fake_result(code, code, kwargs["lookback_years"])
        result["asset_provenance"].update(
            asset_admission_kind="candidate",
            asset_manifest=str(candidate_manifest.relative_to(tmp_path)),
            asset_manifest_sha256="b" * 64,
        )
        return result

    monkeypatch.setattr(report, "check_coverage", fake_coverage)
    monkeypatch.setattr(report, "calculate_etfs", fake_calculator)
    monkeypatch.setattr(report, "calculate_etf", fake_calculate_etf)
    payload = report.build_payload(tmp_path)

    assert coverage_calls == ["159611"]
    assert calculator_calls == [("159611", 1), ("159611", 2), ("159611", None)]
    for window in payload["windows"]:
        records = {record["code"]: record for record in window["etfs"]}
        assert records["159611"]["assetAdmissionKind"] == "candidate"
        assert records["510300"]["assetAdmissionKind"] == "published"
    assert {source["admissionKind"] for source in payload["assetSources"]} == {
        "candidate", "published",
    }
    assert payload["assetReleaseVersion"] == "mixed"
    assert payload["candidateAssetCount"] == 1

    html = report.render(payload)
    assert "已验收隔离候选" in html
    assert "正式 latest" in html
    assert "全历史候选覆盖" in html
    assert "数据资产" in html
