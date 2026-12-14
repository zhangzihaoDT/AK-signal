"""Compute the core card HPR dimensions from same-date, source-checked histories."""
import csv
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from src.common.indicators.hpr import calculate
from src.market_facts.calendar import SessionCalendar

WINDOWS = (1, 2)
MA_WINDOWS = (20, 40, 120)


def checked_bytes(path, expected):
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != expected:
        raise ValueError(f'行情文件摘要不匹配：{path}')
    return content


def history(root, path, digest, start, end):
    content = checked_bytes(root / path, digest)
    rows = csv.DictReader(io.StringIO(content.decode('utf-8')))
    return {r['trade_date']: Decimal(r['close']) for r in rows
            if start <= r['trade_date'] <= end}


def card_history(root, facts, row):
    receipt = facts.get('input_receipt', {}).get(row['provider'])
    if not receipt:
        return {}
    path = root / receipt['snapshot_manifest']
    manifest = json.loads(checked_bytes(path, receipt['manifest_sha256']))
    record = next((r for r in manifest['records'] if r['key'] == row['key']), {})
    filename = record.get('snapshot_file') or record.get('file')
    if not filename:
        return {}
    snapshot = json.loads(checked_bytes(
        path.parent / filename, record.get('snapshot_sha256') or record['sha256']))
    if snapshot['snapshot_id'] != row['snapshot_id']:
        raise ValueError(f'{row["code"]} 卡片与行情快照不一致')
    return {bar['source_trade_date']: Decimal(str(bar['close'])) for bar in snapshot['bars']}


def archived_histories(root, day):
    assets = {}
    base = root / 'data/audits/index_history'
    for path in sorted(base.glob('*/manifest.json')):
        manifest = json.loads(path.read_bytes())
        if manifest['trade_date'] <= day:
            for asset in manifest['assets']:
                key = (asset['symbol'], asset['provider'])
                if key not in assets or asset['end'] > assets[key]['end']:
                    assets[key] = asset
    return assets


def index_history(root, scopes, assets, facts, row, day):
    code = row['code']
    scope = scopes.get(code)
    if scope and scope['end'] >= day:
        prices = history(root, scope['source'], scope['source_sha256'], scope['start'], day)
        return 'csindex', prices

    provider = row['provider']
    asset = assets.get((code, provider))
    if asset and asset['end'] == day:
        ref = asset['price_file']
        return provider, history(root, ref['path'], ref['sha256'], asset['start'], day)

    recent = card_history(root, facts, row)
    if asset and recent:
        ref = asset['price_file']
        earlier = history(root, ref['path'], ref['sha256'], asset['start'], asset['end'])
        overlap = earlier.keys() & recent.keys()
        if overlap and all(earlier[d] == recent[d] for d in overlap):
            return provider, earlier | recent
    return provider, recent


def calculate_card_payoffs(root, scopes, facts, supplemental):
    stamp = facts['trade_date']
    day = f'{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}'
    calendar = SessionCalendar.load(root / 'config/market_calendars/XSHG.json')
    assets = archived_histories(root, day)
    rows = [r for r in facts['rows'] if r['category'] == 'broad']
    if supplemental:
        rows.append(supplemental['row'])
    results = {}
    with TemporaryDirectory() as directory:
        directory = Path(directory)
        sessions = directory / 'calendar.csv'
        sessions.write_text('trade_date\n' + ''.join(f'{session}\n' for session in calendar.days))
        for row in rows:
            if row['status'] != 'AVAILABLE' or row['source_trade_date'] != day:
                continue
            provider, prices = index_history(root, scopes, assets, facts, row, day)
            if prices.get(day) != Decimal(str(row['close'])):
                continue
            path = directory / f'{row["code"]}.csv'
            with path.open('w', newline='') as stream:
                writer = csv.writer(stream)
                writer.writerow(['trade_date', 'close'])
                writer.writerows(sorted(prices.items()))
            spec = dict(symbol=row['code'], series_mode='benchmark', price_basis='price_index',
                        source=provider, prices_csv=path.name, calendar_csv=sessions.name,
                        calendar_start=str(calendar.start), calendar_end=str(calendar.end),
                        source_window_start=min(prices))
            results[row['code']] = {
                str(years): calculate(spec, day, lookback_years=years, base_dir=directory)
                for years in WINDOWS
            }
    return results


def card_moving_averages(root, scopes, facts, supplemental):
    """Average the same source-checked closes used by the HPR cards.

    The daily facts expose only the registered MA30/MA50/MA200 windows, so the
    page's MA20/MA40/MA120 cells are derived here from the identical audited
    series; a card without a verified target-day close gets no average.
    """
    day = f'{facts["trade_date"][:4]}-{facts["trade_date"][4:6]}-{facts["trade_date"][6:]}'
    assets = archived_histories(root, day)
    rows = [r for r in facts['rows'] if r['category'] == 'broad']
    if supplemental:
        rows.append(supplemental['row'])
    averages = {}
    for row in rows:
        if row['status'] != 'AVAILABLE' or row['source_trade_date'] != day:
            continue
        _, prices = index_history(root, scopes, assets, facts, row, day)
        if prices.get(day) != Decimal(str(row['close'])):
            continue
        sessions = sorted(prices)
        averages[row['code']] = {
            f'ma{window}': float(sum(prices[session] for session in sessions[-window:]) / window)
            for window in MA_WINDOWS if len(sessions) >= window
        }
    return averages
