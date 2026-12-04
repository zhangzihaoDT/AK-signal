from copy import replace
from datetime import date, datetime, timedelta, timezone
import shutil
from pathlib import Path

import pytest

from scripts.exploration.a_share_index_technical_analysis import updater as u
from src.market_facts import core_indices as m
from src.market_facts.calendar import SessionCalendar
from src.market_facts.contract import build_snapshot
from src.market_facts.tencent_source import from_payload, tx_symbol

ROOT = Path(__file__).resolve().parents[2]
DATE = date(2026, 12, 3)
FETCHED = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)


def fallback_item(code='000300'):
    item = next(i for i in m.definitions(ROOT)[0] if i.code == code)
    return replace(item, provider='tencent', provider_symbol=tx_symbol(item))


def session_rows(count=245):
    calendar = SessionCalendar.load(ROOT / 'config/market_calendars/XSHG.json')
    days = [day for day in calendar.days if day <= DATE][-count:]
    return [dict(source_trade_date=day.isoformat(), date_evidence='source_dated_daily',
                 open=1000 + index, high=1002 + index, low=998 + index, close=1001 + index,
                 volume=None, turnover=None) for index, day in enumerate(days)]


def payload(rows, name='沪深300', code='000300'):
    return {'code': 0, 'data': {'sh000300': {
        'qt': {'sh000300': ['1', name, code]},
        'day': [[row['source_trade_date'], str(row['open']), str(row['close']),
                 str(row['high']), str(row['low']), '100.00'] for row in rows],
    }}}


def test_tencent_payload_preserves_index_level_facts():
    item = fallback_item()
    snapshot, evidence = from_payload(m.identity(item), item.name, item.code,
                                      payload(session_rows()), DATE, DATE - timedelta(days=365), FETCHED)
    assert evidence['name'] == item.name and evidence['code'] == item.code
    assert snapshot['target_trade_date'] == DATE.isoformat()
    calendar = SessionCalendar.load(ROOT / 'config/market_calendars/XSHG.json')
    row = m.observe(item, snapshot, calendar, DATE.strftime('%Y%m%d'))
    assert row['status'] == 'AVAILABLE' and row['ma200_status'] == 'OK'
    assert row['provider'] == 'tencent' and row['close'] == 1001 + len(session_rows()) - 1


@pytest.mark.parametrize('name,code,message', [
    ('中证500', '000300', 'identity'),
    ('沪深300', '000905', 'identity'),
    ('沪深300', '000300', 'target'),
])
def test_tencent_rejects_identity_or_target_mismatch(name, code, message):
    item = fallback_item()
    rows = session_rows(60) if message == 'target' else session_rows()
    if message == 'target':
        rows = rows[:-1]
    with pytest.raises(ValueError, match=message):
        from_payload(m.identity(item), name, code, payload(rows), DATE, DATE - timedelta(days=365), FETCHED)


def test_tencent_rejects_invalid_ohlc():
    item = fallback_item()
    rows = payload(session_rows(60))
    rows['data']['sh000300']['day'][-1][3] = '1.00'
    with pytest.raises(ValueError, match='OHLC'):
        from_payload(m.identity(item), item.name, item.code, rows, DATE, DATE - timedelta(days=365), FETCHED)


def test_tencent_fallback_replaces_only_unavailable_longbridge_rows(tmp_path):
    (tmp_path / 'config/market_calendars').mkdir(parents=True)
    shutil.copyfile(ROOT / 'config/market_calendars/XSHG.json', tmp_path / 'config/market_calendars/XSHG.json')
    items = [item for item in m.definitions(ROOT)[0] if item.provider == 'longbridge']
    rows = [m._empty(item, DATE.strftime('%Y%m%d'), 'FETCH_FAILED') for item in items]
    facts = {'rows': rows, 'input_receipt': {}, 'module': m.module_status(rows)}

    def fake_fetch(identity, name, code, target, start, raw):
        raw.write_bytes(b'{"code":0}')
        snapshot = build_snapshot(identity, session_rows(), target, FETCHED)
        return snapshot, {'symbol': identity.provider_symbol, 'name': name, 'code': code,
                          'source_trade_date': DATE.isoformat(),
                          'target_close': snapshot['bars'][-1]['close'], 'rows': len(snapshot['bars'])}

    candidate = u._apply_tencent_fallback(tmp_path, DATE, items, facts, {}, fetcher=fake_fetch)
    assert set(candidate['fallback']['keys']) == {item.key for item in items}
    assert all(row['provider'] == 'tencent' and row['status'] == 'AVAILABLE' for row in candidate['rows'])
    assert candidate['module']['providers'] == ['tencent'] and candidate['module']['available_count'] == 7
    receipt = candidate['input_receipt']['tencent']
    assert (tmp_path / receipt['snapshot_manifest']).is_file()


def test_tencent_fallback_fails_closed_on_incomplete_history(tmp_path):
    (tmp_path / 'config/market_calendars').mkdir(parents=True)
    shutil.copyfile(ROOT / 'config/market_calendars/XSHG.json', tmp_path / 'config/market_calendars/XSHG.json')
    item = next(item for item in m.definitions(ROOT)[0] if item.provider == 'longbridge')
    facts = {'rows': [m._empty(item, DATE.strftime('%Y%m%d'), 'FETCH_FAILED')],
             'input_receipt': {}, 'module': {'status': 'unavailable'}}

    def short_fetch(identity, name, code, target, start, raw):
        raw.write_bytes(b'{}')
        snapshot = build_snapshot(identity, session_rows(60), target, FETCHED)
        return snapshot, {'symbol': identity.provider_symbol, 'name': name, 'code': code,
                          'source_trade_date': DATE.isoformat(),
                          'target_close': snapshot['bars'][-1]['close'], 'rows': 60}

    with pytest.raises(ValueError, match='Tencent fallback failed validation'):
        u._apply_tencent_fallback(tmp_path, DATE, [item], facts, {}, fetcher=short_fetch)
