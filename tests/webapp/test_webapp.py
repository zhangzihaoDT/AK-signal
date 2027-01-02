"""Tests for the AKsignal V2.1 read-only local web service."""
from __future__ import annotations

import json
import shutil
import socket
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts.maintenance import aksignal_web_service as web_service
from src.research import product_registry
from src.webapp import catalog, render
from src.webapp.server import AksignalHTTPServer, create_server

ROOT = Path(__file__).resolve().parents[2]
SHANGHAI = ZoneInfo("Asia/Shanghai")
FIXED_NOW = datetime(2026, 12, 29, 9, 0, tzinfo=SHANGHAI)


def _freeze_catalog_clock(monkeypatch, now):
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    monkeypatch.setattr(catalog, "datetime", FixedDatetime)


def _request(server, path, *, method="GET", headers=None):
    """Drive one request over a socketpair so offline tests never connect out.

    The repository's offline sitecustomize hook denies socket.connect and
    getaddrinfo; a socketpair exercises the real handler without either.
    """
    client, server_side = socket.socketpair()

    def serve():
        try:
            server.finish_request(server_side, ("127.0.0.1", 0))
        finally:
            server_side.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    sent = {
        "Host": f"127.0.0.1:{server.server_address[1]}",
        "Connection": "close",
    }
    sent.update(headers or {})
    lines = [f"{method} {path} HTTP/1.1", *(f"{k}: {v}" for k, v in sent.items())]
    client.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
    chunks = []
    while chunk := client.recv(65536):
        chunks.append(chunk)
    client.close()
    thread.join(timeout=5)
    head, _, body = b"".join(chunks).partition(b"\r\n\r\n")
    status_line, *header_lines = head.decode("latin-1").split("\r\n")
    response_headers = {}
    for line in header_lines:
        name, _, value = line.partition(":")
        response_headers[name.strip().lower()] = value.strip()
    return int(status_line.split(" ", 2)[1]), response_headers, body


@pytest.fixture()
def running(monkeypatch):
    # _request drives the real handler over socketpair. No TCP listener or
    # serve_forever thread participates in these offline request tests.
    monkeypatch.setattr(AksignalHTTPServer, "server_bind", lambda self: None)
    monkeypatch.setattr(AksignalHTTPServer, "server_activate", lambda self: None)
    servers = []

    def start(root):
        server = create_server(root, "127.0.0.1", 0)
        servers.append(server)
        return server

    try:
        yield start
    finally:
        for server in servers:
            server.server_close()


@pytest.fixture()
def delivery_root(tmp_path):
    """Minimal delivery root: real registry + calendar, one synthetic product."""
    config = tmp_path / "config"
    config.mkdir(parents=True)
    shutil.copyfile(ROOT / "config/research_products.yaml", config / "research_products.yaml")
    shutil.copyfile(ROOT / "config/a_share_calendar.json", config / "a_share_calendar.json")
    artifact_dir = tmp_path / "data/audits/etf_risk_calculator"
    artifact_dir.mkdir(parents=True)
    _write_risk_page(artifact_dir / "etf_risk_calculator.html", "2026-12-28")
    (artifact_dir / "companion.txt").write_text("sibling asset", encoding="utf-8")
    release = tmp_path / "data/sources/etf_adjusted/v1.1/watchlist_daily_750k/latest"
    release.mkdir(parents=True)
    (release / "release.json").write_text(
        json.dumps({"status": "ACCEPTED", "trade_date": "2026-12-28"}), encoding="utf-8"
    )
    return tmp_path


def _write_risk_page(path: Path, data_date: str) -> None:
    path.write_text(
        "<!doctype html><html><head>"
        f'<meta name="data-date" content="{data_date}">'
        "</head><body><h1>ETF 风险计算器</h1></body></html>",
        encoding="utf-8",
    )


def test_snapshot_is_a_read_only_registry_projection():
    snapshot = catalog.build_snapshot(ROOT, now=FIXED_NOW)
    registry = product_registry.load_registry(ROOT, check_paths=False)
    ids = [item["id"] for item in snapshot["products"]]
    assert sorted(ids) == sorted(item["id"] for item in registry["products"])
    assert snapshot["version"] == (ROOT / "VERSION").read_text().strip()
    assert snapshot["service"] == "aksignal"
    assert snapshot["counts"]["total"] == len(ids)
    assert sum(
        value for key, value in snapshot["counts"].items() if key != "total"
    ) == len(ids)
    for item in snapshot["products"]:
        assert item["freshness_status"] in catalog.FRESHNESS_STATUSES
        assert item["artifact_url"] == f"/products/{item['id']}/" if item["artifact"] else (
            item["artifact_url"] is None
        )


def test_live_projection_follows_changed_artifact_without_restart(delivery_root, running):
    server = running(delivery_root)
    status, _, body = _request(server, "/api/products/etf-risk-calculator")
    assert status == 200
    detail = json.loads(body)
    assert detail["data_as_of"] == "2026-12-28"
    assert detail["artifact_url"] == "/products/etf-risk-calculator/"
    # The detail view exposes the stable registry definition, not only live state.
    assert detail["generation"]["entrypoint"]
    assert detail["data_dependencies"]
    assert detail["freshness"]["data_probe"] == "etf_risk_page_data_date"

    _write_risk_page(
        delivery_root / "data/audits/etf_risk_calculator/etf_risk_calculator.html",
        "2026-12-25",
    )
    status, _, body = _request(server, "/api/products")
    products = {item["id"]: item for item in json.loads(body)["products"]}
    assert products["etf-risk-calculator"]["data_as_of"] == "2026-12-25"


def test_home_page_is_server_rendered_from_live_registry(delivery_root, running):
    server = running(delivery_root)
    status, headers, body = _request(server, "/")
    assert status == 200
    assert headers["content-type"] == "text/html; charset=utf-8"
    assert headers["cache-control"] == "no-store"
    text = body.decode("utf-8")
    assert "AKsignal" in text and "研究产品" in text
    assert 'href="/products/etf-risk-calculator/"' in text
    assert "2026-12-28" in text


def test_artifact_and_sibling_files_are_served_read_only(delivery_root, running):
    server = running(delivery_root)
    status, headers, body = _request(server, "/products/etf-risk-calculator/")
    assert status == 200
    assert headers["content-type"] == "text/html; charset=utf-8"
    assert b"ETF" in body
    status, headers, body = _request(
        server, "/products/etf-risk-calculator/companion.txt"
    )
    assert status == 200
    assert body == b"sibling asset"
    assert headers["x-content-type-options"] == "nosniff"

    # Without the trailing slash the browser would resolve relative links wrongly.
    status, headers, _ = _request(server, "/products/etf-risk-calculator")
    assert status == 308
    assert headers["location"] == "/products/etf-risk-calculator/"

    status, _, _ = _request(server, "/products/unknown-product/")
    assert status == 404
    status, _, body = _request(server, "/products/etf-risk-calculator/../../.."
                                     "/config/a_share_calendar.json")
    assert status == 404
    assert b"a_share_calendar" not in body


def test_invalid_host_and_mutating_methods_are_rejected(delivery_root, running):
    server = running(delivery_root)
    status, _, _ = _request(server, "/", headers={"Host": "evil.example"})
    assert status == 403
    status, headers, _ = _request(server, "/api/products", method="POST")
    assert status == 405
    assert headers["allow"] == "GET, HEAD"
    status, headers, body = _request(server, "/api/health", method="HEAD")
    assert status == 200
    assert body == b""
    assert int(headers["content-length"]) > 0


def test_health_endpoint_reports_service_identity(delivery_root, running):
    server = running(delivery_root)
    status, _, body = _request(server, "/api/health")
    assert status == 200
    payload = json.loads(body)
    assert payload["ok"] is True
    assert payload["service"] == "aksignal"
    assert payload["api_contract"] == "v1"
    assert payload["counts"]["total"] == len(
        product_registry.load_registry(delivery_root, check_paths=False)["products"]
    )


def test_render_escapes_registry_text():
    snapshot = {
        "version": "2.1.0",
        "generated_at": "2026-12-29T09:00:00+08:00",
        "expected_as_of": "2026-12-28",
        "counts": {"total": 1, "fresh": 1},
        "products": [{
            "id": "xss-test",
            "name": "<script>alert(1)</script>",
            "kind": "测试",
            "subtitle": "副标题",
            "description": "描述",
            "update_policy": "on_demand",
            "freshness_status": "FRESH",
            "data_as_of": "2026-12-28",
            "expected_as_of": "2026-12-28",
            "artifact": "data/x.html",
            "artifact_url": "/products/xss-test/",
            "artifact_modified_at": "2026-12-29T08:00:00+08:00",
            "limitation": "none",
        }],
    }
    text = render.render_catalog(snapshot)
    assert "<script>alert(1)</script>" not in text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in text
    assert 'href="/products/xss-test/"' in text
    assert "2026-12-29 09:00" in text


def test_svc_manifest_block_is_added_once_and_removable():
    original = '[settings]\nscan_ports = "3000-9999"\n'
    added = web_service.add_service_block(original)
    assert added.count("[services.aksignal]") == 1
    assert web_service.add_service_block(added) == added
    assert 'kind   = "agent"' in added
    assert 'health = "/api/health"' in added
    assert web_service.remove_service_block(added) == original
    assert web_service.remove_service_block(original) == original


def test_plist_runs_the_read_only_web_module_on_the_fixed_address():
    plist = web_service.build_plist(ROOT)
    arguments = plist["ProgramArguments"]
    assert arguments == [
        "/bin/bash", str(ROOT / "scripts/maintenance/aksignal_web_runner.sh"),
    ]
    runner = (ROOT / "scripts/maintenance/aksignal_web_runner.sh").read_text(
        encoding="utf-8"
    )
    assert "-m src.webapp --host 127.0.0.1 --port 8765" in runner
    assert '"$ROOT/.venv/bin/python"' in runner
    assert plist["WorkingDirectory"] == str(ROOT)
    assert plist["RunAtLoad"] is True
    assert plist["Label"] == "local.aksignal.web"


def test_watchlist_progress_is_visible_in_catalog_and_progress_api(delivery_root, running,
                                                                  monkeypatch):
    from src.common.watchlist_runtime import STATE_PATH

    root = delivery_root
    calendar_dir = root / "config/market_calendars"
    calendar_dir.mkdir(parents=True)
    shutil.copyfile(ROOT / "config/market_calendars/XSHG.json", calendar_dir / "XSHG.json")
    state = root / STATE_PATH
    (state / "scheduler/2026-12-29").mkdir(parents=True)
    (state / "scheduler/2026-12-29/20261229-203000.json").write_text(json.dumps({
        "slot": "2030", "target": "2026-12-29",
    }), encoding="utf-8")
    (state / "scheduler/pending.json").write_text(json.dumps({
        "target": "2026-12-29", "attempted_slots": ["2030"],
        "next_check_at": "2026-12-29T21:05:00+08:00", "manual_required": False,
    }), encoding="utf-8")
    (state / "last_run.json").write_text(json.dumps({
        "target": "2026-12-29", "status": "FAILED", "failure_class": "SOURCE_NOT_READY",
        "failure_reason": "SINA_PROBE_WAIT",
        "probe": {"status": "WAIT", "ready": 0, "sample_size": 6,
                  "label": "新浪抽查 0/6 · 等待"},
        "attempt": {"stages": [
            {"stage": "start"}, {"stage": "sina_probe"}, {"stage": "finished"},
        ]},
    }), encoding="utf-8")
    now = datetime(2026, 12, 29, 20, 36, tzinfo=SHANGHAI)
    _freeze_catalog_clock(monkeypatch, now)
    snapshot = catalog.build_snapshot(root, now=now)
    watch = next(item for item in snapshot["products"] if item["id"] == "etf-volume-watch")
    assert watch["watchlist_progress"]["phase"] == "WAITING_SOURCE"
    assert "正式数据 12/28" in watch["progress_label"]
    assert "新浪抽查 0/6" in watch["progress_label"]
    assert "新浪抽查 0/6" in render.render_catalog(snapshot)
    server = running(root)
    status, _, body = _request(server, "/api/products/etf-volume-watch/progress")
    assert status == 200
    payload = json.loads(body)
    assert payload["probe"]["ready"] == 0


@pytest.mark.parametrize('now,expected', [
    (datetime(2026, 12, 29, 20, 41, tzinfo=SHANGHAI), '2026-12-29T21:05:00+08:00'),
    (datetime(2026, 12, 30, 8, 45, tzinfo=SHANGHAI), '2026-12-30T08:40:00+08:00'),
])
def test_catch_up_window_is_waiting_in_web_and_api(delivery_root, running, monkeypatch,
                                                 now, expected):
    calendar_dir = delivery_root / 'config/market_calendars'
    calendar_dir.mkdir(parents=True)
    shutil.copyfile(ROOT / 'config/market_calendars/XSHG.json', calendar_dir / 'XSHG.json')

    _freeze_catalog_clock(monkeypatch, now)
    snapshot = catalog.build_snapshot(delivery_root)
    watch = next(item for item in snapshot['products'] if item['id'] == 'etf-volume-watch')
    assert watch['watchlist_progress']['phase'] == 'WAITING_FIRST'
    assert watch['watchlist_progress']['next_check_at'] == expected
    assert not watch['watchlist_progress']['manual_required']
    assert '待人工处理' not in watch['progress_label']
    assert '下次检查' in render.render_catalog(snapshot)
    before = {p: p.read_bytes() for p in delivery_root.rglob('*') if p.is_file()}
    status, _, body = _request(running(delivery_root), '/api/products/etf-volume-watch/progress')
    assert status == 200
    payload = json.loads(body)
    assert payload['phase'] == 'WAITING_FIRST'
    assert payload['next_check_at'] == expected and not payload['manual_required']
    assert {p: p.read_bytes() for p in delivery_root.rglob('*') if p.is_file()} == before
