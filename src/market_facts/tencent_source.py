"""Tencent native index daily bars, used only as an explicit research fallback.

The formal core-index chain keeps its registered providers. This adapter serves the
ashare-cycle topic when the registered provider is temporarily unavailable and the
operator asks for the topic backup. It preserves the raw response, verifies the
index name/code, and never relabels Tencent rows as another provider.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import json
import math
from pathlib import Path
import time

import requests

from .contract import build_snapshot

ENDPOINT = 'https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get'
HEADERS = {'User-Agent': 'Mozilla/5.0'}


def tx_symbol(item) -> str:
    prefix = {'SSE': 'sh', 'SZSE': 'sz'}.get(item.exchange)
    if prefix is None or len(item.code) != 6 or not item.code.isdigit():
        raise ValueError('unsupported Tencent index symbol')
    return f'{prefix}{item.code}'


def decode(body: str) -> dict:
    text = body.strip()
    if '=' in text:
        text = text.split('=', 1)[1].strip().rstrip(';')
    payload = json.loads(text)
    if payload.get('code') != 0:
        raise ValueError('Tencent response unsuccessful')
    if not isinstance(payload.get('data'), dict):
        raise ValueError('Tencent response data missing')
    return payload


def from_payload(identity, name: str, code: str, payload: dict, target: date, start: date,
                 fetched_at: datetime) -> tuple[dict, dict]:
    symbol = identity.provider_symbol
    data = payload.get('data', {}).get(symbol)
    if not isinstance(data, dict):
        raise ValueError('Tencent payload missing symbol')
    quote = data.get('qt', {}).get(symbol)
    if not (isinstance(quote, list) and len(quote) > 2 and quote[1] == name and quote[2] == code):
        raise ValueError('Tencent index identity mismatch')
    records = data.get('day')
    if not isinstance(records, list):
        raise ValueError('Tencent day field missing')
    bars = []
    for record in records:
        if not isinstance(record, list) or len(record) < 6:
            raise ValueError('Tencent row schema invalid')
        day = date.fromisoformat(record[0])
        if day < start or day > target:
            continue
        try:
            open_price, close, high, low = (float(record[index]) for index in (1, 2, 3, 4))
        except (TypeError, ValueError) as exc:
            raise ValueError('Tencent price invalid') from exc
        if not all(math.isfinite(value) and value > 0 for value in (open_price, close, high, low)):
            raise ValueError('Tencent price invalid')
        if not low <= min(open_price, close) <= max(open_price, close) <= high:
            raise ValueError('Tencent OHLC range invalid')
        # Volume/amount units are not certified for this endpoint and facts do not use them.
        bars.append({'source_trade_date': day.isoformat(), 'date_evidence': 'source_dated_daily',
                     'open': open_price, 'high': high, 'low': low, 'close': close,
                     'volume': None, 'turnover': None})
    if not bars or bars[-1]['source_trade_date'] != target.isoformat():
        raise ValueError('Tencent target bar missing')
    snapshot = build_snapshot(identity, bars, target, fetched_at)
    evidence = {'symbol': symbol, 'name': quote[1], 'code': quote[2],
                'source_trade_date': bars[-1]['source_trade_date'],
                'target_close': bars[-1]['close'], 'rows': len(bars)}
    return snapshot, evidence


def fetch_snapshot(identity, name: str, code: str, target: date, start: date, raw_path: Path,
                   *, attempts: int = 3) -> tuple[dict, dict]:
    params = {'_var': 'kline_day',
              'param': f'{identity.provider_symbol},day,{start:%Y-%m-%d},{target:%Y-%m-%d},640,'}
    last_error = None
    for attempt in range(attempts):
        if attempt:
            time.sleep(2 ** attempt)
        record = None
        try:
            response = requests.get(ENDPOINT, params=params, headers=HEADERS, timeout=(5, 20))
            raw_path.parent.mkdir(parents=True, exist_ok=True)
            raw_path.write_bytes(response.content)
            response.raise_for_status()
            record = decode(response.text)
            return from_payload(identity, name, code, record, target, start,
                                datetime.now(timezone.utc))
        except (requests.RequestException, ValueError, json.JSONDecodeError) as exc:
            last_error = f'{type(exc).__name__}: {str(exc)[:200]}'
    raise ValueError(f'Tencent request failed: {last_error}')
