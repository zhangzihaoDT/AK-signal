import sys

import pytest
import yaml

from src.market_facts import asset_registry as registry


@pytest.fixture
def definitions():
    return tuple(
        yaml.safe_load((registry.ROOT / "config" / name).read_text())
        for name in ("data_assets.yaml", "research_products.yaml")
    )


def test_real_inventory_is_offline_and_tracks_consumers(definitions):
    catalog, products = definitions
    assets, users = registry.inventory(catalog, products)
    assert len(products["products"]) == 9
    assert set(users["etf-watchlist-adjusted-750k"]) == {
        "etf-volume-watch",
        "etf-risk-calculator",
        "new-energy-industry-watch",
    }
    assert "basket-compare-v2" in users["xshg-calendar"]
    assert assets["etf-watchlist-baseline-archive"]["status"] == "retained"
    assert "grid-trading-holdings" not in assets
    for product in products["products"]:
        for dep in product["data_dependencies"]:
            if dep["kind"] == "asset":
                assert product["id"] in users[dep["id"]]
    products["products"].pop(1)
    assert (
        "etf-volume-watch"
        not in registry.inventory(catalog, products)[1]["etf-watchlist-adjusted-750k"]
    )


@pytest.mark.parametrize(
    "change",
    [
        {"status": "fresh"},
        {"data_as_of": "2026-12-21"},
        {"owner": "missing.py"},
        {"source_contract": "../outside"},
        {"reader": ""},
        {"storage": "/tmp/escape"},
        {"storage": "data/../outside"},
        {"storage": "data/**/x"},
        {"storage": "data//x"},
        {"storage": "config/market_calendars/XSHG.json"},
        {"id": "xshg-calendar"},
    ],
)
def test_invalid_asset(definitions, change):
    definitions[0]["assets"][0].update(change)
    with pytest.raises(ValueError):
        registry.inventory(*definitions)


@pytest.mark.parametrize(
    "change", [{"id": "missing"}, {"path": "data/wrong"}, {"kind": "external"}]
)
def test_drift(definitions, change):
    definitions[1]["products"][0]["data_dependencies"][0].update(change)
    with pytest.raises(ValueError):
        registry.inventory(*definitions)


def test_retired_dependency(definitions):
    next(a for a in definitions[0]["assets"] if a["id"] == "az-position-snapshot")["status"] = (
        "retired"
    )
    with pytest.raises(ValueError, match="invalid asset reference"):
        registry.inventory(*definitions)


def test_delivery_paths_are_opt_in_and_bounded(tmp_path):
    with pytest.raises(ValueError, match="missing"):
        registry.require_path(tmp_path, "data/*/latest")
    version = tmp_path / "data/day/version"
    version.mkdir(parents=True)
    link = version.parent / "latest"
    link.symlink_to("version")
    registry.require_path(tmp_path, "data/*/latest")
    link.unlink()
    link.symlink_to(tmp_path.parent)
    with pytest.raises(ValueError, match="escapes"):
        registry.require_path(tmp_path, "data/*/latest")


def test_cli_no_delivery_writes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["assets", "list"])
    assert registry.main() == 0
    assert "etf-watchlist-adjusted-750k" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["assets", "check", "--delivery-root", str(tmp_path)])
    assert registry.main() == 1
    assert "missing path" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_calendar_cannot_fall_back_to_unregistered_config(definitions):
    assets = definitions[0]["assets"]
    assets.remove(next(a for a in assets if a["id"] == "xshg-calendar"))
    with pytest.raises(ValueError, match="xshg-calendar"):
        registry.inventory(*definitions)


@pytest.mark.parametrize("kind", ["runtime", "external"])
@pytest.mark.parametrize("mode", ["retained-path", "null-path", "local-source", "blank"])
def test_disguised_local_dependency(definitions, kind, mode):
    from src.research import product_registry

    catalog, products = definitions
    dep = next(
        d
        for p in products["products"]
        for d in p["data_dependencies"]
        if d["id"] == "az-position-snapshot"
    )
    next(a for a in catalog["assets"] if a["id"] == dep["id"])["status"] = "retired"
    dep.update(id="alias", kind=kind, source="test")
    if mode == "null-path":
        dep["path"] = None
    elif mode in ("local-source", "blank"):
        path = dep.pop("path")
        dep["source"] = "./" + path if mode == "local-source" else " "
    with pytest.raises(ValueError):
        registry.inventory(catalog, products)
    assert product_registry.validate_registry(products, check_paths=False)


@pytest.mark.parametrize("field", ["owner", "source_contract"])
@pytest.mark.parametrize(
    "path", ["data/latest/report.md", "docs/private/input.md", "docs/link/a.md"]
)
def test_non_static_definition(tmp_path, field, path):
    actual = tmp_path / path.replace("link/", "real/")
    actual.parent.mkdir(parents=True)
    actual.touch()
    if "link/" in path:
        (tmp_path / "docs/link").symlink_to("real")
    with pytest.raises(ValueError, match="unsupported|linked"):
        registry.require_definition(tmp_path, path, owner=field == "owner")


def test_delivery_watchlist_structure(tmp_path):
    from src.market_facts.etf_adjusted.identity import WATCHLIST_STATE

    state = tmp_path / WATCHLIST_STATE
    latest = state / "latest"
    version = state / "versions/v1"
    asset = version / "asset"
    asset.mkdir(parents=True)
    path = (WATCHLIST_STATE / "latest").as_posix()
    registry.check_watchlist(None, path)
    with pytest.raises(ValueError, match="unexpected"):
        registry.check_watchlist(None, "data/other")
    latest.mkdir()
    with pytest.raises(ValueError):
        registry.check_watchlist(tmp_path, path)
    latest.rmdir()
    latest.symlink_to(asset)
    with pytest.raises(ValueError, match="versions"):
        registry.check_watchlist(tmp_path, path)
    latest.unlink()
    latest.symlink_to("versions/v1")
    with pytest.raises(ValueError, match="manifest"):
        registry.check_watchlist(tmp_path, path)
    manifest = asset / "manifest.json"
    (state / "other").touch()
    manifest.symlink_to(state / "other")
    with pytest.raises(ValueError, match="redirected"):
        registry.check_watchlist(tmp_path, path)
    manifest.unlink()
    manifest.write_text("{}")
    registry.check_watchlist(tmp_path, path)
