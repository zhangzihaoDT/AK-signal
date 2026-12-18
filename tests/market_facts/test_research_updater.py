from datetime import date, datetime
import json
from pathlib import Path
import shutil
from zoneinfo import ZoneInfo
from zipfile import ZipFile

import pandas as pd
import pytest

from scripts.exploration.a_share_index_technical_analysis import updater as u
from scripts.exploration.a_share_index_technical_analysis import pipeline

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 24, 12, tzinfo=ZoneInfo('Asia/Shanghai'))


@pytest.fixture
def archive(tmp_path):
    calendar = tmp_path / 'config/market_calendars/XSHG.json'
    calendar.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / 'config/market_calendars/XSHG.json', calendar)
    scopes = {}
    for code in ('000905', '000852'):
        source = tmp_path / f'{code}.csv'
        row = u.parse_row(code, date(2026, 11, 20), record(code))
        pd.DataFrame([row]).to_csv(source, index=False)
        audit = tmp_path / f'{code}.audit.json'
        u.save_json(audit, {'outputs_sha256': {source.name: u.digest(source)}})
        scopes[code] = dict(source=source.name, source_sha256=u.digest(source), source_audit=audit.name,
                            start='2026-11-20', end='2026-11-20', bars=1)
    manifest = tmp_path / 'sources.json'
    u.save_json(manifest, dict(provider='csindex', price_basis='index_level', indices=scopes))
    return tmp_path, manifest


def record(code, pe=20.0):
    return dict(indexCode=code, open=100.0, high=110.0, low=90.0, close=105.0,
                tradingVol=1000.0, tradingValue=2000.0, peg=pe)


def fake_fetch(folder, start, end, code, name):
    return {start: record(code), end: record(code, pe=None)}, {'file': 'mock.json'}


def test_incremental_publish_and_repeat_without_requests(archive, monkeypatch):
    root, manifest = archive
    calls = []

    def fetch(*args):
        calls.append(args)
        return fake_fetch(*args)

    monkeypatch.setattr(u, 'fetch', fetch)
    u.update(root, manifest, now=NOW)
    saved = manifest.read_bytes()
    for scope in json.loads(saved)['indices'].values():
        frame = pd.read_csv(root / scope['source'])
        assert frame.trade_date.tolist() == ['2026-11-20', '2026-11-23']
        assert pd.isna(frame.pe_ttm.iloc[-1])
        assert scope['end'] == '2026-11-23' and scope['bars'] == 2
    u.update(root, manifest, now=NOW)
    assert len(calls) == 2
    assert manifest.read_bytes() == saved
    assert all(call[1:3] == (date(2026, 11, 20), date(2026, 11, 23)) for call in calls)


@pytest.mark.parametrize('failure', ['missing_target', 'revised_overlap', 'bad_ohlc'])
def test_second_index_failure_preserves_manifest(archive, monkeypatch, failure):
    root, manifest = archive
    original = manifest.read_bytes()

    def fetch(*args):
        rows, receipt = fake_fetch(*args)
        if args[3] == '000852':
            if failure == 'missing_target':
                rows.pop(args[2])
            elif failure == 'revised_overlap':
                rows[args[1]]['peg'] = 21.0
            else:
                rows[args[2]]['high'] = 1.0
        return rows, receipt

    monkeypatch.setattr(u, 'fetch', fetch)
    with pytest.raises((ValueError, AssertionError)):
        u.update(root, manifest, now=NOW)
    assert manifest.read_bytes() == original


def test_weekend_future_and_calendar_bounds():
    calendar = u.SessionCalendar.load(ROOT / 'config/market_calendars/XSHG.json')
    assert u.target_session(calendar, date(2026, 11, 23), NOW) == date(2026, 11, 20)
    with pytest.raises(ValueError, match='future'):
        u.target_session(calendar, date(2026, 11, 25), NOW)
    with pytest.raises(ValueError, match='outside coverage'):
        u.target_session(calendar, calendar.start, NOW)


def test_concurrent_updater_rejected(archive):
    root, manifest = archive
    lock = root / 'data/audits/a_share_index_technical_analysis/updater.lock'
    lock.parent.mkdir(parents=True)
    with lock.open('a') as stream:
        u.fcntl.flock(stream, u.fcntl.LOCK_EX | u.fcntl.LOCK_NB)
        with pytest.raises(RuntimeError, match='another updater'):
            u.update(root, manifest, now=NOW)


def test_data_refresh_writes_acceptance_receipt_without_building_product(archive, monkeypatch):
    root, manifest = archive
    payload = json.loads(manifest.read_text())
    payload["topic"] = "ashare-cycle"
    u.save_json(manifest, payload)
    product = root / "data/audits/a_share_index_technical_analysis/csi500_price_channel.html"
    product.parent.mkdir(parents=True)
    product.write_bytes(b"previous-product")
    monkeypatch.setattr(u, "fetch", fake_fetch)

    receipt = pipeline.refresh_data(root, manifest_path=manifest, now=NOW)

    assert product.read_bytes() == b"previous-product"
    assert receipt["status"] == "ACCEPTED"
    assert receipt["asOf"] == "2026-11-23"
    assert receipt["manifest"]["changed"] is True
    assert receipt["evidence"]["indices"]["000905"]["end"] == "2026-11-23"
    assert receipt["evidence"]["indices"]["000905"]["bars"] == 2
    assert receipt["evidence"]["indices"]["000852"]["end"] == "2026-11-23"
    assert json.loads(manifest.read_text())["indices"]["000852"]["bars"] == 2
    receipt_path = root / pipeline.REFRESH_RECEIPT_REL
    assert json.loads(receipt_path.read_text())["manifest"]["sha256"] == u.digest(manifest)


def test_data_refresh_failure_preserves_previous_asset_and_acceptance(archive, monkeypatch):
    root, manifest = archive
    payload = json.loads(manifest.read_text())
    payload["topic"] = "ashare-cycle"
    u.save_json(manifest, payload)
    product = root / "data/audits/a_share_index_technical_analysis/csi500_price_channel.html"
    product.parent.mkdir(parents=True)
    product.write_bytes(b"previous-product")
    monkeypatch.setattr(u, "fetch", fake_fetch)
    first = pipeline.refresh_data(root, manifest_path=manifest, now=NOW)
    accepted_manifest = manifest.read_bytes()
    accepted_receipt = (root / pipeline.REFRESH_RECEIPT_REL).read_bytes()
    old_source = json.loads(accepted_manifest)["indices"]["000905"]["source"]
    old_source_bytes = (root / old_source).read_bytes()
    next_now = datetime(2026, 11, 25, 12, tzinfo=ZoneInfo("Asia/Shanghai"))

    def failing_fetch(folder, start, end, code, name):
        rows, receipt = {
            start: record(code, pe=None),
            end: record(code, pe=None),
        }, {"file": "mock.json"}
        if code == "000852":
            rows.pop(end)
        return rows, receipt

    monkeypatch.setattr(u, "fetch", failing_fetch)
    with pytest.raises(ValueError):
        pipeline.refresh_data(root, manifest_path=manifest, now=next_now)

    assert manifest.read_bytes() == accepted_manifest
    assert (root / pipeline.REFRESH_RECEIPT_REL).read_bytes() == accepted_receipt
    assert (root / old_source).read_bytes() == old_source_bytes
    assert product.read_bytes() == b"previous-product"
    assert first["asOf"] == "2026-11-23"


def _fake_generator(root, manifest_path, output_path):
    manifest = json.loads(manifest_path.read_text())
    as_of = manifest["indices"]["000905"]["end"]
    output_path.write_text(f"<html>{as_of}</html>", encoding="utf-8")
    archive = output_path.with_name(f"{manifest['topic']}.zip")
    with ZipFile(archive, "w") as bundle:
        bundle.writestr("ashare-cycle/sources.json", manifest_path.read_bytes())


def test_product_build_uses_acceptance_and_preserves_old_output_on_failure(archive, monkeypatch):
    root, manifest = archive
    payload = json.loads(manifest.read_text())
    payload["topic"] = "ashare-cycle"
    u.save_json(manifest, payload)
    product_dir = root / "data/audits/a_share_index_technical_analysis"
    product_dir.mkdir(parents=True)
    html = product_dir / "csi500_price_channel.html"
    html.write_bytes(b"old-html")
    (product_dir / "ashare-cycle.zip").write_bytes(b"old-zip")
    generator = root / pipeline.GENERATOR_REL
    generator.parent.mkdir(parents=True)
    generator.write_text("# generator fixture\n", encoding="utf-8")
    monkeypatch.setattr(u, "fetch", fake_fetch)
    pipeline.refresh_data(root, manifest_path=manifest, now=NOW)
    monkeypatch.setattr(pipeline, "_run_generator", _fake_generator)

    built = pipeline.build_product(root, manifest_path=manifest, now=NOW)

    assert built["status"] == "BUILT"
    assert built["asOf"] == "2026-11-23"
    assert built["input"]["manifest"]["sha256"] == u.digest(manifest)
    assert built["outputs"]["html"]["sha256"] == u.digest(html)
    assert built["networkUsed"] is False
    assert html.read_text() == "<html>2026-11-23</html>"
    assert (product_dir / "ashare-cycle.zip").is_file()
    final_html = html.read_bytes()
    final_zip = (product_dir / "ashare-cycle.zip").read_bytes()
    final_receipt = (root / pipeline.BUILD_RECEIPT_REL).read_bytes()

    def fail(*args, **kwargs):
        raise RuntimeError("generator failed")

    monkeypatch.setattr(pipeline, "_run_generator", fail)
    with pytest.raises(RuntimeError, match="generator failed"):
        pipeline.build_product(root, manifest_path=manifest, now=NOW)

    assert html.read_bytes() == final_html
    assert (product_dir / "ashare-cycle.zip").read_bytes() == final_zip
    assert (root / pipeline.BUILD_RECEIPT_REL).read_bytes() == final_receipt


def test_product_build_rejects_unaccepted_manifest_before_generation(archive, monkeypatch):
    root, manifest = archive
    payload = json.loads(manifest.read_text())
    payload["topic"] = "ashare-cycle"
    u.save_json(manifest, payload)
    monkeypatch.setattr(u, "fetch", fake_fetch)
    pipeline.refresh_data(root, manifest_path=manifest, now=NOW)
    monkeypatch.setattr(pipeline, "_run_generator", _fake_generator)
    data = json.loads(manifest.read_text())
    data["subtitle"] = "changed after acceptance"
    u.save_json(manifest, data)
    html = root / "data/audits/a_share_index_technical_analysis/csi500_price_channel.html"
    html.write_bytes(b"old-html")

    with pytest.raises(ValueError, match="accepted receipt"):
        pipeline.build_product(root, manifest_path=manifest, now=NOW)

    assert html.read_bytes() == b"old-html"
