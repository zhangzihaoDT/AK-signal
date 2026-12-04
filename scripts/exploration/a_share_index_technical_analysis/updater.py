"""Manually extend the research snapshots through the preceding CN session."""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import fcntl
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
from uuid import uuid4
from zoneinfo import ZoneInfo

# Support both direct invocation and python -m from the repository.
REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import pandas as pd
from requests import RequestException

from scripts.audits.backfill_csi500 import INDICES, fetch, positive, save_json
from src.common.batch_release import atomic_json
from src.etf_signal.data_source import fetch_etf_hist
from src.market_facts import core_indices
from src.market_facts.calendar import SessionCalendar
from src.market_facts.core_indices import Index, identity, observe
from src.market_facts.csindex_source import fetch_snapshot

TOPIC = Path(__file__).resolve().parent


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def update_dual_innovation_card(root, target=None):
    observation = (root / 'outputs').resolve() / 'observation'
    published = max(observation.glob('core_indices_????????.json'), default=None)
    if target is None:
        if published is None:
            return
        target = datetime.strptime(json.loads(published.read_text())['trade_date'], '%Y%m%d').date()
    stamp = target.strftime('%Y%m%d')
    cache = root / 'data/audits/a_share_index_technical_analysis' / f'dual_innovation_{stamp}.json'
    if cache.exists():
        return
    calendar = SessionCalendar.load(root / 'config/market_calendars/XSHG.json')
    now = datetime.now(timezone.utc)
    if target not in calendar.days or now < datetime.fromisoformat(calendar.closes[str(target)]):
        raise ValueError('dual innovation card requires a complete session')
    start = next(day for day in calendar.days if day >= target - timedelta(days=365))
    item = Index('dual_innovation', '科创创业50', '931643', 'CSI', 'research', '931643', 'SSE', 'csindex')
    raw = (root / 'data/sources/csindex/raw/a_share_index_technical_analysis/931643'
           / stamp / uuid4().hex / 'response.json')
    raw.parent.mkdir(parents=True)
    snapshot = fetch_snapshot(identity(item), item.name, target, start, raw)
    row = observe(item, snapshot, calendar, stamp)
    if row['status'] != 'AVAILABLE' or row['ma200_status'] != 'OK':
        raise ValueError(f'dual innovation card failed validation: {row["reason"] or row["ma200_status"]}')
    atomic_json(cache, {'trade_date': stamp, 'row': row, 'raw': str(raw.relative_to(root)),
                        'raw_sha256': digest(raw), 'request_start': str(start)})


def _tencent_item(item):
    """Copy a registered Longbridge broad index to an explicit Tencent fallback identity."""
    from dataclasses import replace
    from src.market_facts.tencent_source import tx_symbol
    if item.provider != 'longbridge' or not item.provider_symbol:
        raise ValueError('Tencent fallback only supports registered Longbridge broad indices')
    return replace(item, provider='tencent', provider_symbol=tx_symbol(item))


def _apply_tencent_fallback(root, target, items, facts, references, fetcher=None):
    """Fill unavailable Longbridge broad-index rows from Tencent, preserving receipts."""
    from src.market_facts.tencent_source import ENDPOINT, fetch_snapshot as fetch_tencent

    fetcher = fetcher or fetch_tencent
    stamp = target.strftime('%Y%m%d')
    calendar = SessionCalendar.load(root / 'config/market_calendars/XSHG.json')
    by_key = {item.key: item for item in items}
    rows = [dict(row) for row in facts['rows']]
    failed = [index for index, row in enumerate(rows)
              if (row['status'] != 'AVAILABLE' or row['ma200_status'] != 'OK')
              and row['provider'] == 'longbridge' and row['category'] == 'broad']
    if not failed:
        return facts
    folder = root / 'data/sources/tencent/raw/core_indices/runs' / stamp / uuid4().hex
    folder.mkdir(parents=True, exist_ok=False)
    records, checks = [], {}
    for index in failed:
        row = rows[index]
        item = by_key[row['key']]
        fallback_item = _tencent_item(item)
        raw = folder / f'{item.key}.http.json'
        snapshot, evidence = fetcher(
            identity(fallback_item), item.name, item.code, target,
            target - timedelta(days=core_indices.HISTORY_CALENDAR_DAYS), raw)
        snapshot_path = folder / f'{item.key}.json'
        atomic_json(snapshot_path, snapshot)
        observed = core_indices.observe(fallback_item, snapshot, calendar, stamp)
        if observed['status'] != 'AVAILABLE' or observed['ma200_status'] != 'OK':
            raise ValueError(f"{item.code}: Tencent fallback failed validation: "
                             f"{observed['reason'] or observed['ma200_status']}")
        reference = references.get(item.code)
        if reference:
            path, expected = reference
            path = root / path
            if digest(path) != expected:
                raise ValueError(f'{item.code}: Tencent reference hash mismatch')
            frame = pd.read_csv(path, dtype={'trade_date': str})
            close = frame.loc[frame.trade_date == target.isoformat(), 'close']
            if len(close) != 1:
                raise ValueError(f'{item.code}: Tencent reference target missing')
            difference = abs(float(close.iloc[0]) - observed['close'])
            if difference > 0.011:
                raise ValueError(f'{item.code}: Tencent close differs from official index close')
            checks[item.code] = {'reference': str(path.relative_to(root)),
                                 'reference_close': float(close.iloc[0]),
                                 'tencent_close': observed['close'],
                                 'abs_difference': difference}
        records.append({'key': item.key, 'symbol': fallback_item.provider_symbol,
                        'name': evidence['name'], 'code': evidence['code'],
                        'raw_file': raw.name, 'raw_sha256': digest(raw),
                        'snapshot_file': snapshot_path.name,
                        'snapshot_sha256': digest(snapshot_path),
                        'snapshot_id': snapshot['snapshot_id'],
                        'source_trade_date': observed['source_trade_date'],
                        'target_close': observed['close'],
                        'cross_check': checks.get(item.code)})
        rows[index] = observed

    manifest = {'trade_date': stamp, 'provider': 'tencent', 'endpoint': ENDPOINT,
                'price_basis': 'index_level', 'target_trade_date': target.isoformat(),
                'generated_at': datetime.now(timezone.utc).isoformat(), 'records': records}
    manifest_path = folder / 'manifest.json'
    atomic_json(manifest_path, manifest)
    candidate = dict(facts)
    candidate['rows'] = rows
    candidate['module'] = core_indices.module_status(rows)
    candidate['fallback'] = {'provider': 'tencent', 'reason': 'REGISTERED_PROVIDER_UNAVAILABLE',
                             'keys': [record['key'] for record in records],
                             'cross_checks': checks}
    candidate['input_receipt'] = {
        **facts['input_receipt'],
        'tencent': {'snapshot_manifest': str(manifest_path.relative_to(root)),
                    'manifest_sha256': digest(manifest_path)},
    }
    return candidate


def _validate_tencent_fallback(root, facts, stamp, items, signature):
    """Recompute fallback rows from immutable Tencent snapshots and unchanged receipts."""
    fallback = facts.get('fallback') or {}
    receipt = facts.get('input_receipt', {}).get('tencent')
    if fallback.get('provider') != 'tencent' or not receipt:
        raise ValueError('Tencent fallback receipt missing')
    manifest_path = root / receipt['snapshot_manifest']
    if digest(manifest_path) != receipt['manifest_sha256']:
        raise ValueError('Tencent fallback manifest hash mismatch')
    manifest = json.loads(manifest_path.read_bytes())
    if (manifest.get('trade_date') != stamp or manifest.get('provider') != 'tencent'
            or manifest.get('price_basis') != 'index_level'):
        raise ValueError('Tencent fallback manifest contract mismatch')
    folder = manifest_path.parent
    keys = [record['key'] for record in manifest['records']]
    if keys != fallback.get('keys') or len(set(keys)) != len(keys):
        raise ValueError('Tencent fallback key list mismatch')
    by_key = {item.key: item for item in items}
    base = {key: value for key, value in facts['input_receipt'].items() if key != 'tencent'}
    expected = core_indices.consume(root, stamp, items, signature, base)
    actual = {row['key']: row for row in facts['rows']}
    for row in expected:
        if row['key'] in keys:
            if row['status'] == 'AVAILABLE' and row['ma200_status'] == 'OK':
                raise ValueError('Tencent fallback replaced an available index row')
            continue
        if actual[row['key']] != row:
            raise ValueError('Tencent fallback changed a non-fallback index row')
    calendar = SessionCalendar.load(root / 'config/market_calendars/XSHG.json')
    for record in manifest['records']:
        snapshot_path = folder / record['snapshot_file']
        if digest(snapshot_path) != record['snapshot_sha256']:
            raise ValueError('Tencent fallback snapshot hash mismatch')
        snapshot = json.loads(snapshot_path.read_bytes())
        if snapshot['snapshot_id'] != record['snapshot_id']:
            raise ValueError('Tencent fallback snapshot id mismatch')
        item = by_key[record['key']]
        fallback_item = _tencent_item(item)
        if fallback_item.provider_symbol != record['symbol']:
            raise ValueError('Tencent fallback symbol mismatch')
        if actual[record['key']] != core_indices.observe(fallback_item, snapshot, calendar, stamp):
            raise ValueError('Tencent fallback row differs from its snapshot')
    if facts['module'] != core_indices.module_status(facts['rows']):
        raise ValueError('Tencent fallback module status mismatch')
    incomplete = [row['key'] for row in facts['rows']
                  if row['status'] != 'AVAILABLE' or row['ma200_status'] != 'OK']
    if incomplete:
        raise ValueError(f'Tencent fallback still incomplete: {", ".join(incomplete)}')


def update_core_cards(root, target, batch, *, allow_tencent=False, references=None):
    stamp = target.strftime('%Y%m%d')
    items, signature = core_indices.definitions(root)
    published = root / 'outputs' / 'observation' / f'core_indices_{stamp}.json'
    if published.is_file():
        facts = json.loads(published.read_text())
        provenance = '正式日报'
    else:
        receipt = {}
        for provider in sorted({item.provider for item in items}):
            subset = [item for item in items if item.provider == provider]
            receipt[provider] = core_indices.acquire(root, stamp, subset, signature, publish_partition=False)
        rows = core_indices.consume(root, stamp, items, signature, receipt)
        facts = {'rule_version': core_indices.RULE_VERSION, 'trade_date': stamp, 'registry_hash': signature,
                 'generated_at': datetime.now(timezone.utc).isoformat(), 'input_receipt': receipt,
                 'rows': rows, 'module': core_indices.module_status(rows)}
        provenance = '专题同日快照'
    core_indices.validate_document(facts, stamp, root)
    incomplete = [f"{row['code']}:{row['reason'] or row['ma200_status']}" for row in facts['rows']
                  if row['category'] == 'broad' and (row['status'] != 'AVAILABLE' or row['ma200_status'] != 'OK')]
    if incomplete and allow_tencent:
        facts = _apply_tencent_fallback(root, target, items, facts, references or {})
        if facts.get('fallback'):
            _validate_tencent_fallback(root, facts, stamp, items, signature)
            provenance = f'{provenance} · 腾讯备份补齐'
        incomplete = [f"{row['code']}:{row['reason'] or row['ma200_status']}" for row in facts['rows']
                      if row['category'] == 'broad' and (row['status'] != 'AVAILABLE' or row['ma200_status'] != 'OK')]
    if incomplete:
        raise ValueError(f'核心宽基卡片未通过验收：{", ".join(incomplete)}')
    update_dual_innovation_card(root, target)
    path = root / 'data/audits/a_share_index_technical_analysis' / batch / 'core_indices.json'
    atomic_json(path, facts)
    return {'source': str(path.relative_to(root)), 'source_sha256': digest(path),
            'trade_date': stamp, 'provenance': provenance}


def extend_etf(root, scope, target, calendar, batch):
    previous = root / scope['source']
    if digest(previous) != scope['source_sha256']:
        raise ValueError(f"{scope['symbol']}: ETF snapshot hash mismatch")
    last = date.fromisoformat(scope['end'])
    if last == target:
        return scope
    if last > target:
        raise ValueError(f"{scope['symbol']}: ETF snapshot exceeds target")
    code = scope['symbol'].split('.')[0]
    frame = fetch_etf_hist(code, last.strftime('%Y%m%d'), target.strftime('%Y%m%d'), sources=('sina',))
    expected = [day for day in calendar.days if last <= day <= target]
    if frame.empty or frame['date'].dt.date.tolist() != expected:
        raise ValueError(f'{code}: incomplete Sina daily range')
    if (not frame.fund_code.eq(code).all() or not frame.price_provider.eq(scope['provider']).all()
            or not frame.price_endpoint.eq(scope['endpoint']).all()
            or not frame.series_price_basis.eq(scope['price_basis']).all()
            or not all(map(positive, frame['close']))):
        raise ValueError(f'{code}: unexpected ETF source, basis or close')
    history = pd.read_parquet(previous)
    if frame['close'].iloc[0] != history['close'].iloc[-1]:
        raise ValueError(f'{code}: ETF overlapping close changed')
    updated = pd.concat([history, frame.iloc[1:]], ignore_index=True)
    path = previous.parent.with_name(batch) / previous.name
    path.parent.mkdir(parents=True, exist_ok=True)
    updated.to_parquet(path, index=False)
    pd.testing.assert_frame_equal(updated, pd.read_parquet(path))
    return dict(scope, source=str(path.relative_to(root)), source_sha256=digest(path),
                end=str(target), bars=len(updated))


def target_session(calendar, as_of, now):
    if as_of > now.date():
        raise ValueError('as-of must not be in the future')
    target = calendar.expected_session(as_of - timedelta(days=1))
    if now < datetime.fromisoformat(calendar.closes[target.isoformat()]):
        raise ValueError('target session has not closed')
    return target


def load_frame(root, scope, code):
    source = root / scope['source']
    if digest(source) != scope['source_sha256']:
        raise ValueError(f'{code}: input CSV hash mismatch')
    frame = pd.read_csv(source, dtype={'trade_date': str, 'index_code': str}, float_precision='round_trip')
    if (not frame.trade_date.is_unique or not frame.trade_date.is_monotonic_increasing
            or not frame.index_code.eq(code).all() or not frame.source.eq('csindex').all()
            or not frame.price_basis.eq('index_level').all()):
        raise ValueError(f'{code}: invalid source identity or dates')
    selected = frame.loc[frame.trade_date.between(scope['start'], scope['end'])]
    if (selected.empty or len(selected) != scope['bars']
            or selected.trade_date.iloc[0] != scope['start']
            or frame.trade_date.iloc[-1] != scope['end']):
        raise ValueError(f'{code}: source range differs from manifest')
    audit_path = root / scope['source_audit']
    audit = json.loads(audit_path.read_bytes())
    if audit['outputs_sha256'][source.name] != digest(source):
        raise ValueError(f'{code}: source audit mismatch')
    inputs = {'source': scope['source'], 'source_sha256': digest(source),
              'audit': scope['source_audit'], 'audit_sha256': digest(audit_path)}
    if 'pe_ttm' not in frame:
        enriched = source.parent.with_name(source.parent.name + '-pe-ttm') / source.name
        enriched_audit = audit_path.parent.with_name(audit_path.parent.name + '-pe-ttm') / audit_path.name
        metadata = json.loads(enriched_audit.read_bytes())
        if digest(enriched) != metadata['outputs_sha256'][source.name]:
            raise ValueError(f'{code}: PE-TTM seed hash mismatch')
        pe_frame = pd.read_csv(enriched, dtype={'trade_date': str, 'index_code': str}, float_precision='round_trip')
        pd.testing.assert_frame_equal(pe_frame.drop(columns='pe_ttm'), frame, check_exact=True)
        frame = pe_frame
        inputs['pe_seed'] = {'source': str(enriched.relative_to(root)),
                             'sha256': digest(enriched),
                             'audit': str(enriched_audit.relative_to(root)),
                             'audit_sha256': digest(enriched_audit)}
    return frame, inputs


def parse_row(code, day, record):
    prices = {key: record[key] for key in ('open', 'high', 'low', 'close')}
    o, h, l, c = prices.values()
    if not all(map(positive, prices.values())) or not l <= min(o, c) <= max(o, c) <= h:
        raise ValueError(f'{code} {day}: invalid OHLC')
    pe = record['peg']
    if pe is not None and (type(pe) not in (int, float) or not math.isfinite(pe)):
        raise ValueError(f'{code} {day}: invalid PE-TTM')
    for field in ('tradingVol', 'tradingValue'):
        value = record.get(field)
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
            raise ValueError(f'{code} {day}: invalid {field}')
    return dict(trade_date=str(day), index_code=code, source='csindex', price_basis='index_level',
                pre_launch=day < INDICES[code][2], **prices,
                volume_source_value=record.get('tradingVol'),
                amount_source_value=record.get('tradingValue'), price_status='OHLC_VALID', pe_ttm=pe)


def extend(root, scope, code, target, calendar, batch, now):
    frame, inputs = load_frame(root, scope, code)
    last = date.fromisoformat(scope['end'])
    if last > target:
        raise ValueError(f'{code}: current data extend beyond requested T-1')
    if last == target and 'pe_seed' not in inputs:
        return scope
    paths = {layer: root / 'data/sources/csindex' / layer / 'history' / code / batch
             for layer in ('raw', 'processed', 'audits')}
    for path in paths.values():
        path.mkdir(parents=True, exist_ok=True)
    receipts = []
    while last < target:
        # Bound long catch-ups and overlap on a genuine session to avoid copied start records.
        end = calendar.expected_session(min(target, last + timedelta(days=365)))
        records, receipt = fetch(paths['raw'], last, end, code, INDICES[code][0])
        receipt['file'] = str((paths['raw'] / receipt['file']).relative_to(root))
        receipts.append(receipt)
        expected = {day for day in calendar.days if last <= day <= end}
        if set(records) != expected:
            raise ValueError(f'{code}: incomplete daily range, missing={sorted(expected - records.keys())}, '
                             f'unexpected={sorted(records.keys() - expected)}')
        rows = [parse_row(code, day, records[day]) for day in sorted(records)]
        overlap = pd.DataFrame(rows[:1], columns=frame.columns)
        pd.testing.assert_frame_equal(frame.tail(1).reset_index(drop=True), overlap,
                                      check_dtype=False, check_exact=True, obj=f'{code} overlap')
        frame = pd.concat([frame, pd.DataFrame(rows[1:], columns=frame.columns)], ignore_index=True)
        last = end
    for column in ('pe_ttm', 'volume_source_value', 'amount_source_value'):
        frame[column] = frame[column].astype('float64')
    csv_path = paths['processed'] / f'{code}.csv'
    parquet_path = paths['processed'] / f'{code}.parquet'
    frame.to_csv(csv_path, index=False)
    frame.to_parquet(parquet_path, index=False)
    pd.testing.assert_frame_equal(frame, pd.read_parquet(parquet_path))
    pd.testing.assert_frame_equal(frame, pd.read_csv(csv_path, dtype={'trade_date': str, 'index_code': str}, float_precision='round_trip'),
                                  check_dtype=False, check_exact=False, rtol=1e-14)
    selected = frame.loc[frame.trade_date.between(scope['start'], str(target))]
    audit_path = paths['audits'] / 'audit.json'
    save_json(audit_path, dict(index_code=code, generated_at=now.isoformat(), target_trade_date=str(target),
                              inputs=inputs, requests=receipts, rows=len(frame),
                              calendar_sha256=calendar.digest, calendar_authority=calendar.authority,
                              pe_ttm_source_field='peg', pe_ttm_units='multiple',
                              pe_ttm_share_basis='calculation_shares',
                              pe_ttm_null_rows=int(frame.pe_ttm.isna().sum()),
                              outputs_sha256={p.name: digest(p) for p in (csv_path, parquet_path)}))
    return dict(scope, source=str(csv_path.relative_to(root)), source_sha256=digest(csv_path),
                source_audit=str(audit_path.relative_to(root)), end=str(target), bars=len(selected))


def update(root, manifest_path, as_of=None, now=None, *, allow_tencent=False):
    now = now or datetime.now(ZoneInfo('Asia/Shanghai'))
    now = now.astimezone(ZoneInfo('Asia/Shanghai'))
    calendar = SessionCalendar.load(root / 'config/market_calendars/XSHG.json')
    target = target_session(calendar, as_of or now.date(), now)
    lock_path = root / 'data/audits/a_share_index_technical_analysis/updater.lock'
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('another updater is running') from exc
        original = manifest_path.read_bytes()
        manifest = json.loads(original)
        if manifest['provider'] != 'csindex' or manifest['price_basis'] != 'index_level':
            raise ValueError('unsupported source contract')
        candidate = deepcopy(manifest)
        batch = f'research-{target:%Y%m%d}-{uuid4().hex[:12]}'
        for code, scope in manifest['indices'].items():
            candidate['indices'][code] = extend(root, scope, code, target, calendar, batch, now)
        for code, scope in manifest.get('etf_overlays', {}).items():
            candidate['etf_overlays'][code] = extend_etf(root, scope, target, calendar, batch)
        if manifest.get('etf_overlays') and manifest.get('core_cards', {}).get('trade_date') != target.strftime('%Y%m%d'):
            candidate['core_cards'] = update_core_cards(
                root, target, batch, allow_tencent=allow_tencent,
                references={code: (scope['source'], scope['source_sha256'])
                            for code, scope in candidate['indices'].items()})
        if candidate != manifest:
            if manifest_path.read_bytes() != original:
                raise ValueError('sources.json changed during update')
            candidate['update_batch'] = batch
            candidate['updated_at'] = now.isoformat()
            save_json(manifest_path, candidate)
        for code, scope in candidate['indices'].items():
            print(f"{code}: {scope['start']} → {scope['end']}, {scope['bars']} rows", flush=True)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--as-of', type=date.fromisoformat, help='Shanghai reference date, default today')
    parser.add_argument('--data-only', action='store_true', help='Skip HTML and ZIP regeneration')
    parser.add_argument('--cards-only', action='store_true', help='Refresh the published-date card and rebuild HTML/ZIP')
    parser.add_argument('--tencent-fallback', action='store_true',
                        help='Fill unavailable Longbridge broad-index cards from Tencent (topic only)')
    args = parser.parse_args()
    try:
        if not args.cards_only:
            update(REPO, TOPIC / 'sources.json', args.as_of, allow_tencent=args.tencent_fallback)
        if args.cards_only and not args.data_only:
            try:
                stamp = json.loads((TOPIC / 'sources.json').read_text()).get('core_cards', {}).get('trade_date')
                update_dual_innovation_card(REPO, datetime.strptime(stamp, '%Y%m%d').date() if stamp else None)
            except (RequestException, ValueError) as exc:
                raise ValueError(f'双创50专题卡片更新失败：{exc}') from exc
        if not args.data_only:
            subprocess.run([sys.executable, str(TOPIC / 'generate.py'), '--repo-root', str(REPO), '--package'],
                           check=True, cwd=REPO)
            if not args.cards_only:
                subprocess.run([sys.executable, str(REPO / 'dashboards/update_catalog.py')],
                               check=True, cwd=REPO)
    except (RequestException, ValueError, RuntimeError, AssertionError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f'Update failed: {exc}\n')


if __name__ == '__main__':
    main()
