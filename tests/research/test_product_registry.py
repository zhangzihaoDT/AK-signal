import copy
from datetime import date
import json
import os
from pathlib import Path
import time

import pytest
import yaml

from src.research import product_registry as registry


ROOT = Path(__file__).resolve().parents[2]


def _yaml_registry():
    return yaml.safe_load((ROOT / "config/research_products.yaml").read_text(encoding="utf-8"))


def _keys(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from _keys(child)
    elif isinstance(value, list):
        for child in value:
            yield from _keys(child)


def test_registry_has_nine_active_products_without_live_state():
    payload = _yaml_registry()
    assert payload["schema_version"] == 1
    ids = [product["id"] for product in payload["products"]]
    assert len(ids) == 9 and len(set(ids)) == 9
    assert set(ids) == {
        "az-position-watch",
        "etf-volume-watch",
        "etf-risk-calculator",
        "new-energy-industry-watch",
        "csi500-price-channel",
        "holdings-dashboard",
        "ic500-trend-full",
        "a-shape-v2",
        "basket-compare-v2",
    }
    assert all(product["status"] == "active" for product in payload["products"])
    assert registry.validate_registry(payload, ROOT, check_paths=False) == []
    live_state_keys = {"data_as_of", "data_date", "expected_as_of", "freshness_status", "quality_status"}
    assert not (set(_keys(payload)) & live_state_keys)
    for product in payload["products"]:
        if product["id"] in {"holdings-dashboard", "a-shape-v2", "az-position-watch"}:
            assert product["generation"]["standard"] is False
            assert product["generation"]["limitation"]


def test_registry_validation_rejects_duplicates_and_live_date_fields():
    payload = _yaml_registry()
    payload["products"].append(copy.deepcopy(payload["products"][0]))
    errors = registry.validate_registry(payload, ROOT, check_paths=False)
    assert any("duplicate id" in error for error in errors)

    payload = _yaml_registry()
    payload["products"][0]["data_as_of"] = "2026-12-17"
    errors = registry.validate_registry(payload, ROOT, check_paths=False)
    assert any("unknown fields" in error and "data_as_of" in error for error in errors)


def test_registry_validation_rejects_an_invalid_dependency_path(tmp_path):
    payload = _yaml_registry()
    product = payload["products"][0]
    product["artifact"] = {"resolver": "fixed", "path": "data/does-not-exist/report.html"}
    (tmp_path / "config").mkdir(parents=True)
    (tmp_path / "src/common/indicators").mkdir(parents=True)
    (tmp_path / "src/common/indicators/registry.yaml").write_text(
        (ROOT / "src/common/indicators/registry.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    errors = registry.validate_registry(payload, tmp_path, check_paths=True)
    assert any("artifact.path: no matching artifact" in error for error in errors)


@pytest.mark.parametrize(
    "mode,data_as_of,source_as_of,expected,status",
    [
        ("rolling", date(2026, 12, 17), date(2026, 12, 17), date(2026, 12, 17), registry.FRESH),
        ("rolling", date(2026, 12, 14), date(2026, 12, 17), date(2026, 12, 17), registry.STALE_PRODUCT),
        ("rolling", date(2026, 12, 4), date(2026, 12, 4), date(2026, 12, 17), registry.STALE_DATA_ASSET),
        ("manual_input", date(2026, 11, 26), None, date(2026, 12, 17), registry.MANUAL_INPUT_PENDING),
        ("manual_input", date(2026, 12, 17), None, date(2026, 12, 17), registry.FRESH),
        ("fixed", date(2026, 11, 20), None, None, registry.FIXED_SNAPSHOT),
        ("rolling", None, date(2026, 12, 17), date(2026, 12, 17), registry.UNKNOWN),
        ("rolling", date(2026, 12, 17), None, date(2026, 12, 17), registry.UNKNOWN),
        ("manual_input", date(2026, 12, 17), None, None, registry.UNKNOWN),
    ],
)
def test_freshness_classification_covers_all_outcomes(mode, data_as_of, source_as_of, expected, status):
    assert registry.classify_freshness(mode, data_as_of, source_as_of, expected)[0] == status


def test_evaluation_uses_evidence_not_artifact_mtime(tmp_path, monkeypatch):
    product = {
        "id": "evidence-test",
        "name": "evidence test",
        "status": "active",
        "artifact": {"resolver": "fixed", "path": "data/evidence-test/report.html"},
        "freshness": {
            "mode": "manual_input",
            "data_probe": "az_snapshot_trade_date",
            "source_probe": None,
            "reference": "latest_complete_session",
            "note": None,
        },
    }
    report = tmp_path / "data/evidence-test/report.html"
    report.parent.mkdir(parents=True)
    report.write_text("report", encoding="utf-8")
    snapshot = tmp_path / "data/evidence-test/snapshot.json"
    snapshot.write_text(json.dumps({"trade_date": "2026-01-02"}), encoding="utf-8")
    old = time.mktime((2026, 12, 17, 12, 0, 0, 0, 0, -1))
    os.utime(report, (old, old))
    monkeypatch.setattr(registry, "expected_session", lambda root, now=None: date(2026, 1, 2))

    view = registry.evaluate_products(
        tmp_path, registry={"schema_version": 1, "products": [product]}
    )[0]

    assert view["data_as_of"] == "2026-01-02"
    assert view["freshness_status"] == registry.FRESH


def test_evaluation_marks_unknown_when_declared_evidence_is_missing(tmp_path, monkeypatch):
    product = {
        "id": "unknown-test",
        "name": "unknown test",
        "status": "active",
        "artifact": {"resolver": "fixed", "path": "data/unknown-test/report.html"},
        "freshness": {
            "mode": "manual_input",
            "data_probe": "az_snapshot_trade_date",
            "source_probe": None,
            "reference": "latest_complete_session",
            "note": None,
        },
    }
    report = tmp_path / "data/unknown-test/report.html"
    report.parent.mkdir(parents=True)
    report.write_text("report", encoding="utf-8")
    monkeypatch.setattr(registry, "expected_session", lambda root, now=None: date(2026, 1, 2))

    view = registry.evaluate_products(
        tmp_path, registry={"schema_version": 1, "products": [product]}
    )[0]

    assert view["data_as_of"] is None
    assert view["freshness_status"] == registry.UNKNOWN
    assert view["reason"] == "data_date_unavailable"


def test_makefile_exposes_read_only_registry_commands():
    text = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "products-list:" in text
    assert "products-status:" in text
    assert "products-check:" in text


def test_ashare_cycle_registers_separate_refresh_and_offline_build_entries():
    product = next(
        item for item in _yaml_registry()["products"]
        if item["id"] == "csi500-price-channel"
    )
    assert product["data_refresh"]["entrypoint"].endswith("pipeline.py")
    assert product["product_build"]["entrypoint"].endswith("pipeline.py")
    assert "ashare-cycle-refresh" in product["data_refresh"]["command"]
    assert product["product_build"]["command"] == "make ashare-cycle-build"
    assert "ashare-cycle-build" in product["generation"]["command"]
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "ashare-cycle-refresh:" in makefile
    assert "ashare-cycle-build:" in makefile


def test_catalog_is_a_registry_projection_without_a_second_product_list():
    text = (ROOT / "dashboards/update_catalog.py").read_text(encoding="utf-8")
    assert "build_catalog_entries" in text
    for product in _yaml_registry()["products"]:
        # The ETF publication guard names its own card ID; all other definitions
        # and every per-product entry builder must live only in the Registry.
        if product["id"] != "etf-volume-watch":
            assert product["id"] not in text
        assert f"def {product['id'].replace('-', '_')}_entry" not in text
