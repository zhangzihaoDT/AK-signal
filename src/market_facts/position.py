"""Stock close-range position helpers shared by Market Facts consumers."""
from __future__ import annotations

import pandas as pd


WINDOWS = (60, 120, 360)


def position_snapshot(frame: pd.DataFrame, date: str, calendar: pd.DatetimeIndex) -> dict:
    """Stock-specific close-range position; gaps and unknown windows stay unknown.

    No ETF corporate-action detector is applied to stocks: a legitimate 20%
    move is not a fund split. Cache adjustment provenance is reported separately.
    """
    target = pd.Timestamp(date)
    d = frame.copy()
    d['date'] = pd.to_datetime(d['date'])
    d = d[d.date <= target].sort_values('date')
    if d.date.duplicated().any():
        return {'bottom_state': 'UNAVAILABLE', 'long_term_bottom': None, 'reliability': 'DUPLICATE_DATES'}
    calendar = pd.DatetimeIndex(calendar).sort_values().unique()
    calendar = calendar[calendar <= target]
    result = {'bottom_state': 'UNAVAILABLE', 'long_term_bottom': None,
              'reliability': 'MISSING_TARGET', 'history_days': len(d)}
    if d.empty or target not in set(d.date):
        return result
    series = pd.to_numeric(d.set_index('date').close, errors='coerce')
    series = series.reindex(calendar[calendar >= d.date.min()])
    for w in WINDOWS:
        win = series.iloc[-w:]
        reason = ('INSUFFICIENT_HISTORY' if len(win) < w else
                  'DATA_GAP' if win.isna().any() or (win <= 0).any() else
                  'FLAT_WINDOW' if win.max() == win.min() else 'OK')
        result[f'price_pos_{w}'] = float((win.iloc[-1]-win.min())/(win.max()-win.min())*100) if reason == 'OK' else None
        result[f'window_reason_{w}'] = reason
    if result['window_reason_120'] != 'OK' or result['window_reason_360'] != 'OK':
        result['reliability'] = result['window_reason_360'] if result['window_reason_360'] != 'OK' else result['window_reason_120']
        return result
    a, b, c = (result[f'price_pos_{w}'] for w in WINDOWS)
    low = b <= 20 and c <= 20
    result.update(reliability='OK', long_term_bottom=low,
        bottom_state=('DEEP_BOTTOM' if low and a is not None and a <= 20 else
                      'RECOVERING_FROM_BOTTOM' if low and a is not None else
                      'LONG_TERM_LOW' if low else
                      'RECENT_BOTTOM' if a is not None and a <= 20 and c > 20 else 'NORMAL'))
    return result


def position_change(current: dict, previous: dict) -> str:
    a, b = previous.get('long_term_bottom'), current.get('long_term_bottom')
    if a is None or b is None:
        return 'UNKNOWN'
    if a == b:
        return 'UNCHANGED'
    return 'ENTERED_BOTTOM' if b else 'LEFT_BOTTOM'
