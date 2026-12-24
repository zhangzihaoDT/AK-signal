import hashlib
import json
import os
from pathlib import Path
import shutil

from dashboards import update_catalog


ROOT = Path(__file__).resolve().parents[2]


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _copy_registry(root):
    (root / "config").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "config/research_products.yaml", root / "config/research_products.yaml")


def test_catalog_uses_latest_local_report_paths_and_metadata(tmp_path, monkeypatch):
    root = tmp_path
    catalog_path = root / "dashboards/index.html"
    catalog_path.parent.mkdir(parents=True)
    monkeypatch.setattr(update_catalog, "ROOT", root)
    monkeypatch.setattr(update_catalog, "CATALOG", catalog_path)
    _copy_registry(root)

    csi_report = root / "data/audits/a_share_index_technical_analysis/csi500_price_channel.html"
    csi_report.parent.mkdir(parents=True)
    csi_report.write_text("local csi report", encoding="utf-8")
    sources_path = root / "scripts/exploration/a_share_index_technical_analysis/sources.json"
    sources_path.parent.mkdir(parents=True)
    sources_path.write_text(json.dumps({"indices": {
        "000905": {"end": "2026-11-24"},
        "000852": {"end": "2026-11-24"},
    }}), encoding="utf-8")

    old_report = root / "data/audits/holdings_dashboard/20261123/holdings_daily.html"
    latest_report = root / "data/audits/holdings_dashboard/20261124/holdings_daily.html"
    old_report.parent.mkdir(parents=True)
    latest_report.parent.mkdir(parents=True)
    old_report.write_text("old", encoding="utf-8")
    latest_report.write_text("latest", encoding="utf-8")
    (latest_report.parent / "snapshot.json").write_text(json.dumps({
        "queries": {"price_test": {"rows": [{"date": "2026-11-24"}]}},
    }), encoding="utf-8")

    daily = root / "outputs/observation/observation_20261123.html"
    daily.parent.mkdir(parents=True)
    daily.write_text("daily report", encoding="utf-8")
    publication = root / "outputs/run_day/publication.json"
    publication.parent.mkdir(parents=True)
    publication.write_text(json.dumps({"trade_date": "20261123"}), encoding="utf-8")

    basket_folder = root / ".run_day/runs/20261117/test/outputs/research/baskets"
    basket_folder.mkdir(parents=True)
    basket_report = basket_folder / "basket_compare.html"
    basket_report.write_text("basket report", encoding="utf-8")
    basket_manifest = basket_folder / "comparison_manifest.json"
    basket_manifest.write_text(json.dumps({"end": "2026-11-17"}), encoding="utf-8")
    pointer = root / "data/hub/basket_comparison.json"
    pointer.parent.mkdir(parents=True)
    pointer.write_text(json.dumps({
        "directory": ".run_day/runs/20261117/test/outputs/research/baskets",
        "report_sha256": _sha(basket_report),
        "manifest_sha256": _sha(basket_manifest),
    }), encoding="utf-8")

    ic500 = root / "data/audits/ic500_trend/ic500_trend_full.html"
    ic500.parent.mkdir(parents=True)
    ic500.write_text("<p>数据截至 2026-11-23</p>", encoding="utf-8")

    ashape = root / "data/audits/a_shape_v2/official-20261123"
    ashape.mkdir(parents=True)
    (ashape / "a_shape_v2_report.html").write_text("ashape report", encoding="utf-8")
    (ashape / "receipt.json").write_text(json.dumps({"indices": {"000905": {"end": "2026-11-20"}}}), encoding="utf-8")

    for path, timestamp in (
        (basket_report, 1_700_000_100),
        (daily, 1_700_000_400),
        (csi_report, 1_700_000_300),
        (latest_report, 1_700_000_200),
        (ic500, 1_700_000_500),
        (ashape / "a_shape_v2_report.html", 1_700_000_600),
    ):
        os.utime(path, (timestamp, timestamp))

    update_catalog.main()

    html = catalog_path.read_text(encoding="utf-8")
    assert "../data/audits/holdings_dashboard/20261124/holdings_daily.html" in html
    assert "../data/audits/holdings_dashboard/20261123/holdings_daily.html" not in html
    assert "2026-11-24" in html
    assert "file://" not in html
    assert "https://" not in html
    assert "holdings_daily.html" in html
    assert "csi500_price_channel.html" in html
    assert "../.run_day/runs/20261117/test/outputs/research/baskets/basket_compare.html" in html
    assert "../data/audits/ic500_trend/ic500_trend_full.html" in html
    assert "../data/audits/a_shape_v2/official-20261123/a_shape_v2_report.html" in html
    assert "../outputs/observation/observation_20261123.html" not in html
    assert "market-facts-daily" not in html
    assert "发布暂停" not in html
    assert "2026-11-17" in html
    assert "2026-11-20" in html
    assert "grid-template-columns: repeat(3" in html
    assert "按数据截止日降序" in html
    assert 'rel="icon"' in html
    assert "%23C0392B" in html
    order = [
        "csi500-price-channel",
        "holdings-dashboard",
        "ic500-trend-full",
        "a-shape-v2",
        "basket-compare-v2",
    ]
    positions = [html.index(f'id="{item}"') for item in order]
    assert positions == sorted(positions)


def test_etf_risk_calculator_card_and_local_link(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    catalog = root / "dashboards/index.html"
    catalog.parent.mkdir(parents=True)
    monkeypatch.setattr(update_catalog, "ROOT", root)
    monkeypatch.setattr(update_catalog, "CATALOG", catalog)
    _copy_registry(root)
    report = root / "data/audits/etf_risk_calculator/etf_risk_calculator.html"
    report.parent.mkdir(parents=True)
    report.write_text(
        '<!doctype html><html><head><meta name="data-date" content="2026-12-14">'
        '<title>ETF 风险计算器 · 2026-12-14</title></head><body>calculator</body></html>',
        encoding="utf-8",
    )

    update_catalog.main()

    html = catalog.read_text(encoding="utf-8")
    assert "托管观察池调度" in html
    assert "禁止在交付树运行" in html
    assert "--publish" not in html
    assert 'id="etf-risk-calculator"' in html
    assert "ETF 风险计算器" in html
    assert "../data/audits/etf_risk_calculator/etf_risk_calculator.html" in html
    assert "2026-12-14" in html
    entry = next(
        item for item in update_catalog.catalog_entries()
        if item["id"] == "etf-risk-calculator"
    )
    assert entry["data_date"] == "2026-12-14"
    assert entry["status_label"] == "离线工具"
    assert entry["report"] == report
    assert "etf_risk_calculator_report.py" in entry["command"]


def test_pinned_etf_and_catalog_only_recovery(tmp_path, monkeypatch):
    from src.common import watchlist_runtime
    from src.research import etf_watchlist_delivery as delivery
    import pytest

    root = tmp_path.resolve()
    monkeypatch.setattr(watchlist_runtime, "RUNTIME", root / "runtime")
    monkeypatch.setattr(watchlist_runtime, "PRODUCTION", root / "production")
    catalog = root / "dashboards/index.html"
    catalog.parent.mkdir()
    monkeypatch.setattr(update_catalog, "ROOT", root)
    monkeypatch.setattr(update_catalog, "CATALOG", catalog)
    _copy_registry(root)
    state = root / "data/sources/etf_adjusted/v1.1/watchlist_daily_750k"
    version = state / "versions/20261211-test"
    version.mkdir(parents=True)
    (state / "latest").symlink_to(version)
    report = version / "etf_volume_watch.html"
    report.write_text("<title>75万手 ETF 均线观察 · 2026-12-11</title>")
    (version / "release.json").write_text(json.dumps({
        "trade_date": "2026-12-11", "status": "ACCEPTED", "files": {report.name: _sha(report)}}))
    catalog.write_text("prior")
    with monkeypatch.context() as fault:
        def fail_render(entries):
            raise OSError("render failed")
        fault.setattr(update_catalog, "render", fail_render)
        with pytest.raises(OSError):
            delivery.complete(state, version, switched=True)
    assert catalog.read_text() == "prior"
    first = delivery.complete(state, version)
    assert first["delivery_status"] == "DELIVERED"
    assert "versions/20261211-test/" in catalog.read_text()
    catalog.write_text("drift")
    repaired = delivery.complete(state, version)
    assert repaired["delivered_at"] == first["delivered_at"]
    assert repaired["report_sha256"] == _sha(report)

    # A correct ETF card and link alone cannot certify the manual command table.
    entry = next(e for e in update_catalog.catalog_entries() if e["id"] == "etf-volume-watch")
    stale = catalog.read_text().replace(
        update_catalog.command_rows([entry]),
        update_catalog.command_rows([{**entry, "command": "make watchlist-daily --publish"}]),
    )
    assert "--publish" in stale
    catalog.write_text(stale)
    with pytest.raises(ValueError, match="command table"):
        update_catalog.verify_etf(version)
    assert catalog.read_text() == stale
    recovered = delivery.complete(state, version)
    assert "--publish" not in catalog.read_text()
    assert recovered["delivered_at"] == first["delivered_at"]
    assert update_catalog.verify_etf(version)["catalog_sha256"] == _sha(catalog)
