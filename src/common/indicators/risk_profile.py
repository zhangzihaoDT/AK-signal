#!/usr/bin/env python3
"""Deterministic ETF Risk Profile V1.2 operator (HPLR-40D); Python 3.10+, stdlib only."""
from __future__ import annotations

import argparse
import calendar
import csv
import json
import math
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path

HPLR_HORIZON_DAYS = 40
ENGINE_VERSION = '1.2.0'
PROFILE_VERSION = 'ETF Risk Profile V1.2'
QUALITY_STATUSES = (
    'FULL', 'PARTIAL', 'TRUNCATED', 'GAPPED', 'UNVERIFIED',
    'UNAVAILABLE', 'INVALID_DATA',
)
CALCULATION_STATUSES = (
    'OK', 'INSUFFICIENT_HISTORY', 'STALE', 'INVALID_DATA', 'UNAVAILABLE',
)
METRIC_NAMES = (
    'max_drawdown',
    'time_under_water_ratio',
    'longest_drawdown_duration_trading_days',
    'down_day_ratio',
    'rolling_holding_loss_ratio',
)
ALLOWED_BASIS = 'adjusted_etf_close'
PRICE_BASIS_COLUMNS = ('price_basis', 'series_price_basis')


def day(value):
    if not isinstance(value, str):
        raise ValueError('date must be ISO YYYY-MM-DD')
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError('date must be ISO YYYY-MM-DD')
    return parsed


def minus_years(value, years):
    year = value.year - years
    return date(year, value.month, min(value.day, calendar.monthrange(year, value.month)[1]))


def rows(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or not {'trade_date', 'close'}.issubset(reader.fieldnames):
            raise ValueError('price CSV requires trade_date and close')
        yield from reader


def rows_calendar(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or 'trade_date' not in reader.fieldnames:
            raise ValueError('calendar CSV requires trade_date')
        yield from reader


def _basis(value):
    value = (value or '').strip().lower()
    aliases = {
        'qfq': 'adjusted_etf_close',
        'adjusted_qfq': 'adjusted_etf_close',
        '前复权': 'adjusted_etf_close',
        'hfq': 'adjusted_etf_close',
        'adjusted_hfq': 'adjusted_etf_close',
        '后复权': 'adjusted_etf_close',
        'unadjusted': 'unadjusted_close',
        'raw': 'unadjusted_close',
        '不复权': 'unadjusted_close',
    }
    return aliases.get(value, value)


def _ratio(numerator, denominator):
    with localcontext() as context:
        context.prec = 50
        value = float(Decimal(numerator) / Decimal(denominator))
    if not math.isfinite(value):
        raise ValueError('metric outside supported JSON numeric range')
    return value


def _decimal_to_float(value):
    with localcontext() as context:
        context.prec = 50
        result = float(value)
    if not math.isfinite(result):
        raise ValueError('metric outside supported JSON numeric range')
    return result


def _empty_metrics():
    return {name: None for name in METRIC_NAMES}


def _empty_result(spec, requested, lookback_years):
    return dict(
        algorithm_version=ENGINE_VERSION,
        profile_version=PROFILE_VERSION,
        symbol=spec.get('symbol'),
        requested_as_of=requested.isoformat(),
        as_of=None,
        window_mode='lookback' if lookback_years is not None else 'full_history',
        lookback_years=lookback_years,
        holding_period_trading_days=HPLR_HORIZON_DAYS,
        window_start=None,
        window_end=None,
        effective_window_start=None,
        effective_window_end=None,
        effective_calendar_days=None,
        effective_lookback_years=None,
        series_mode='etf',
        price_basis=_basis(spec.get('price_basis', ALLOWED_BASIS)),
        source=spec.get('source'),
        source_endpoint=spec.get('source_endpoint'),
        adjustment_method=spec.get('adjustment_method'),
        listing_date=spec.get('listing_date'),
        listing_date_verified=spec.get('listing_date_verified') is True,
        source_window_start=spec.get('source_window_start'),
        history_start_reason=spec.get('history_start_reason'),
        first_observed_date=None,
        last_observed_date=None,
        n_observations=0,
        expected_observations=None,
        missing_observations=None,
        missing_dates=[],
        point_in_time_verified=spec.get('point_in_time_verified') is True,
        metrics=_empty_metrics(),
        details=dict(
            max_drawdown_peak_date=None,
            max_drawdown_trough_date=None,
            drawdown_episode_count=None,
            longest_drawdown_peak_date=None,
            longest_drawdown_recovery_date=None,
            longest_drawdown_duration_calendar_days=None,
            longest_drawdown_ongoing=None,
            underwater_observations=None,
            return_observations=None,
            down_observations=None,
            holding_window_count=None,
            loss_window_count=None,
        ),
        undefined_metrics=list(METRIC_NAMES),
        calculation_status='UNAVAILABLE',
        data_quality_status='UNAVAILABLE',
        data_quality_flags=[],
        warnings=[],
    )


def calculate(spec, requested_as_of, lookback_years=None, base_dir='.'):
    """Calculate R01-R05 for one explicitly declared ETF adjusted-close series."""
    requested = day(requested_as_of)
    if lookback_years is not None and (
        type(lookback_years) is not int or lookback_years < 1
    ):
        raise ValueError('lookback_years must be a positive integer or null')
    if not isinstance(spec, dict):
        raise ValueError('instrument spec must be an object')

    result = _empty_result(spec, requested, lookback_years)

    def stop(calc_status, message, quality=None):
        result['calculation_status'] = calc_status
        if quality:
            result['data_quality_status'] = quality
        result['warnings'].append(message)
        return result

    if spec.get('holding_days') is not None:
        return stop(
            'INVALID_DATA',
            'holding_days is not a supported parameter; HPLR is fixed at 40 trading days',
            'INVALID_DATA',
        )

    symbol = result['symbol']
    basis = result['price_basis']
    if not isinstance(symbol, str) or not symbol.strip() or not spec.get('prices_csv'):
        return stop('UNAVAILABLE', 'symbol and prices_csv are required', 'UNAVAILABLE')
    if basis != ALLOWED_BASIS:
        return stop(
            'INVALID_DATA',
            f'incompatible price_basis {basis!r}; ETF Risk Profile requires adjusted_etf_close',
            'INVALID_DATA',
        )
    if spec.get('series_mode', 'etf') != 'etf':
        return stop(
            'INVALID_DATA',
            'ETF Risk Profile V1.2 only accepts series_mode=etf',
            'INVALID_DATA',
        )
    if not result['source']:
        result['warnings'].append('source not declared')
        result['data_quality_flags'].append('SOURCE_UNDECLARED')
    if not result['point_in_time_verified']:
        result['warnings'].append('point-in-time provenance not verified')
        result['data_quality_flags'].append('POINT_IN_TIME_UNVERIFIED')

    base_dir = Path(base_dir)
    target = requested
    sessions = None
    calendar_complete = False
    calendar_declared = False
    calendar_start = calendar_end = None
    try:
        if spec.get('calendar_csv'):
            calendar_rows = list(rows_calendar(base_dir / spec['calendar_csv']))
            sessions = {day(row['trade_date']) for row in calendar_rows}
            if not sessions:
                raise ValueError('calendar has no sessions')
            start_value = spec.get('calendar_start')
            end_value = spec.get('calendar_end')
            if (start_value is None) != (end_value is None):
                raise ValueError('calendar_start and calendar_end must be supplied together')
            if start_value and end_value:
                calendar_start, calendar_end = day(start_value), day(end_value)
                if calendar_start > calendar_end or any(
                    not calendar_start <= session <= calendar_end for session in sessions
                ):
                    raise ValueError('invalid calendar coverage declaration')
                calendar_declared = True
                if calendar_start <= requested <= calendar_end:
                    preceding = [session for session in sessions if session <= requested]
                    if not preceding:
                        return stop(
                            'UNAVAILABLE',
                            'calendar contains no session on or before requested date',
                            'UNVERIFIED',
                        )
                    target = max(preceding)
        elif spec.get('calendar_start') or spec.get('calendar_end'):
            raise ValueError('calendar_csv required with calendar coverage bounds')

        start = minus_years(target, lookback_years) if lookback_years is not None else None
        result.update(
            as_of=target.isoformat(),
            window_end=target.isoformat(),
        )

        listing_date_declared = day(spec['listing_date']) if spec.get('listing_date') else None
        listing_date_verified = spec.get('listing_date_verified') is True
        listing_date = listing_date_declared if listing_date_verified else None
        source_start = (
            day(spec['source_window_start']) if spec.get('source_window_start') else None
        )
        if listing_date and listing_date > target:
            return stop('UNAVAILABLE', 'listing_date is after the target date', 'UNVERIFIED')
        if source_start and source_start > target:
            raise ValueError('source_window_start is after the target date')
        result['listing_date'] = (
            listing_date_declared.isoformat() if listing_date_declared else None
        )
        result['listing_date_verified'] = listing_date_verified
        result['source_window_start'] = source_start.isoformat() if source_start else None

        if start is not None:
            expected_start = max(start, listing_date) if listing_date else start
        elif listing_date:
            expected_start = listing_date
        elif source_start:
            expected_start = source_start
        else:
            expected_start = None

        prices = {}
        row_basis_values = set()
        row_adjustments = set()
        for row in rows(base_dir / spec['prices_csv']):
            trade_date = day(row['trade_date'])
            if trade_date > target:
                continue
            if start is not None and trade_date < start:
                continue
            for column in PRICE_BASIS_COLUMNS:
                declared = _basis(row.get(column))
                if declared:
                    row_basis_values.add(declared)
            adjustment = (row.get('adjustment_method') or '').strip().lower()
            if adjustment:
                row_adjustments.add(adjustment)
            price = Decimal(row['close'])
            if (
                not price.is_finite() or price <= 0 or
                not math.isfinite(float(price)) or float(price) == 0
            ):
                raise ValueError(f'invalid close on {trade_date}')
            if trade_date in prices and prices[trade_date] != price:
                raise ValueError(f'conflicting closes on {trade_date}')
            prices[trade_date] = price
        result['n_observations'] = len(prices)
        if not prices:
            result['data_quality_status'] = 'UNAVAILABLE'
            return result
        first, last = min(prices), max(prices)
        if expected_start is None:
            expected_start = first
            history_start_anchored = False
        else:
            history_start_anchored = True
        nominal_start = start if start is not None else expected_start
        result.update(
            window_start=nominal_start.isoformat(),
            effective_window_start=first.isoformat(),
            effective_window_end=last.isoformat(),
            first_observed_date=first.isoformat(),
            last_observed_date=last.isoformat(),
            effective_calendar_days=(last - first).days + 1,
            effective_lookback_years=round((last - first).days / 365.2425, 4),
        )
        if len(row_basis_values) > 1 or (
            row_basis_values and row_basis_values != {basis}
        ):
            raise ValueError(
                f'price series basis mismatch: manifest={basis}, rows={sorted(row_basis_values)}'
            )
        declared_adjustment = (
            spec.get('adjustment_method') or result.get('adjustment_method') or ''
        ).strip().lower()
        if len(row_adjustments) > 1 or (
            row_adjustments and declared_adjustment
            and row_adjustments != {declared_adjustment}
        ):
            raise ValueError(
                'adjustment method mismatch: '
                f'manifest={declared_adjustment or "undeclared"}, '
                f'rows={sorted(row_adjustments)}'
            )
        if row_adjustments and not result['adjustment_method']:
            result['adjustment_method'] = next(iter(row_adjustments))

        expected = None
        missing = []
        if sessions is not None and calendar_declared:
            calendar_complete = (
                calendar_start <= nominal_start and target <= calendar_end
            )
            if calendar_complete:
                expected = {
                    session for session in sessions if expected_start <= session <= target
                }
                if not expected or target not in expected:
                    raise ValueError('calendar does not contain target session')
                extra = set(prices) - sessions
                if extra:
                    raise ValueError(f'price outside trading calendar: {min(extra)}')
                missing = sorted(expected - set(prices))
                result.update(
                    expected_observations=len(expected),
                    missing_observations=len(missing),
                    missing_dates=[value.isoformat() for value in missing],
                )

        quality, flags = _data_quality(
            start=nominal_start,
            target=target,
            expected_start=expected_start,
            source_start=source_start,
            listing_date=listing_date,
            first=first,
            last=last,
            sessions=sessions,
            calendar_complete=calendar_complete,
            calendar_declared=calendar_declared,
            expected=expected,
            missing=missing,
            history_start_anchored=history_start_anchored,
        )
        if not result['source']:
            flags.append('SOURCE_UNDECLARED')
            if quality in {'FULL', 'PARTIAL'}:
                quality = 'UNVERIFIED'
        if result['adjustment_method'] is None or not str(result['adjustment_method']).strip():
            flags.append('ADJUSTMENT_METHOD_UNDECLARED')
            if quality in {'FULL', 'PARTIAL'}:
                quality = 'UNVERIFIED'
        result['data_quality_status'] = quality
        result['data_quality_flags'].extend(
            flag for flag in flags if flag not in result['data_quality_flags']
        )
        if target != requested:
            result['warnings'].append('requested date mapped to previous calendar session')
        if not calendar_complete and sessions is not None:
            result['warnings'].append('full-window trading-calendar coverage not verified')
        elif sessions is None:
            result['warnings'].append('trading calendar not supplied; coverage unverified')
        required_first = min(expected) if expected else expected_start
        if source_start and source_start > required_first:
            result['warnings'].append(
                'source collection began after the required history start'
            )
        if listing_date and start is not None and listing_date > start:
            result['warnings'].append('history window shortened by declared listing date')
        elif listing_date_declared and not listing_date_verified:
            result['warnings'].append('declared listing date is unverified and not used for coverage')
        if not history_start_anchored:
            result['warnings'].append(
                'history start is data-defined; declare source_window_start or a verified listing_date'
            )

        if target not in prices:
            if prices:
                return stop('STALE', 'target-session close missing')
            return stop('UNAVAILABLE', 'no prices in requested window')

        ordered = sorted(prices.items())
        details = _compute_metrics(
            ordered, first, last, result['metrics'], result['details']
        )
        result['undefined_metrics'] = [
            name for name in METRIC_NAMES if result['metrics'][name] is None
        ]
        if result['metrics']['rolling_holding_loss_ratio'] is None:
            result['warnings'].append(
                f'insufficient observations for HPLR-40D ({HPLR_HORIZON_DAYS} trading days)'
            )
        if len(ordered) < 2:
            result['calculation_status'] = 'INSUFFICIENT_HISTORY'
            result['warnings'].append('at least two valid closes are required')
        else:
            result['calculation_status'] = 'OK'
        return result
    except (OSError, ValueError, KeyError, TypeError, InvalidOperation, OverflowError) as exc:
        result['data_quality_status'] = (
            'UNAVAILABLE' if isinstance(exc, OSError) else 'INVALID_DATA'
        )
        result['calculation_status'] = (
            'UNAVAILABLE' if isinstance(exc, OSError) else 'INVALID_DATA'
        )
        result['warnings'].append(str(exc))
        return result


def _compute_metrics(ordered, first, last, metrics, details):
    n = len(ordered)
    if n < 2:
        return details

    running_peak = None
    running_peak_date = None
    max_dd = Decimal(0)
    max_peak_date = None
    max_trough_date = None
    underwater = 0
    for trade_date, price in ordered:
        if running_peak is None or price >= running_peak:
            running_peak = price
            running_peak_date = trade_date
        else:
            underwater += 1
        drawdown = (running_peak - price) / running_peak
        if drawdown > max_dd:
            max_dd = drawdown
            max_peak_date = running_peak_date
            max_trough_date = trade_date

    # Drawdown episodes: peak (high-water mark) -> first recovery to that peak,
    # or right-censored at the last observation when no recovery occurred.
    episodes = []
    i = 0
    while i < n:
        peak_date, peak_price = ordered[i]
        j = i + 1
        while j < n and ordered[j][1] >= peak_price:
            peak_price = max(peak_price, ordered[j][1])
            peak_date = ordered[j][0]
            i = j
            j += 1
        if j >= n:
            break
        k = j
        while k < n and ordered[k][1] < peak_price:
            k += 1
        recovered = k < n
        recovery_date = ordered[k][0] if recovered else None
        duration = (k if recovered else n - 1) - i
        calendar_duration = (
            (recovery_date - peak_date).days if recovered
            else (last - peak_date).days
        )
        episodes.append({
            'peak_date': peak_date,
            'recovery_date': recovery_date,
            'duration_trading_days': duration,
            'duration_calendar_days': calendar_duration,
            'ongoing': not recovered,
        })
        if recovered:
            i = k
        else:
            break

    longest = None
    for episode in episodes:
        if longest is None:
            longest = episode
            continue
        if episode['duration_trading_days'] > longest['duration_trading_days']:
            longest = episode
        elif (
            episode['duration_trading_days'] == longest['duration_trading_days']
            and episode['peak_date'] < longest['peak_date']
        ):
            longest = episode

    down_observations = sum(
        1 for index in range(1, n)
        if ordered[index][1] < ordered[index - 1][1]
    )
    window_count = n - HPLR_HORIZON_DAYS
    loss_windows = None
    if window_count >= 1:
        loss_windows = sum(
            1 for index in range(window_count)
            if ordered[index + HPLR_HORIZON_DAYS][1] < ordered[index][1]
        )

    metrics.update(
        max_drawdown=_decimal_to_float(max_dd) if max_dd else 0.0,
        time_under_water_ratio=_ratio(underwater, n),
        longest_drawdown_duration_trading_days=(
            longest['duration_trading_days'] if longest else 0
        ),
        down_day_ratio=_ratio(down_observations, n - 1),
        rolling_holding_loss_ratio=(
            _ratio(loss_windows, window_count) if loss_windows is not None else None
        ),
    )
    details.update(
        max_drawdown_peak_date=max_peak_date.isoformat() if max_peak_date else None,
        max_drawdown_trough_date=max_trough_date.isoformat() if max_trough_date else None,
        drawdown_episode_count=len(episodes),
        longest_drawdown_peak_date=(
            longest['peak_date'].isoformat() if longest else None
        ),
        longest_drawdown_recovery_date=(
            longest['recovery_date'].isoformat()
            if longest and longest['recovery_date'] else None
        ),
        longest_drawdown_duration_calendar_days=(
            longest['duration_calendar_days'] if longest else 0
        ),
        longest_drawdown_ongoing=longest['ongoing'] if longest else False,
        underwater_observations=underwater,
        return_observations=n - 1,
        down_observations=down_observations,
        holding_window_count=window_count if window_count >= 1 else 0,
        loss_window_count=loss_windows if loss_windows is not None else None,
    )
    return details


def _data_quality(
    *, start, target, expected_start, source_start, listing_date, first, last,
    sessions, calendar_complete, calendar_declared, expected, missing,
    history_start_anchored,
):
    flags = []
    required_first = min(expected) if expected else expected_start
    if source_start and source_start > required_first:
        flags.append('SOURCE_TRUNCATED')
        return 'TRUNCATED', flags
    if first is None or last is None:
        return 'UNAVAILABLE', flags
    if expected is not None and missing:
        internal_missing = [
            session for session in missing
            if first < session < target
        ]
        if internal_missing:
            flags.append('MISSING_EXPECTED_SESSIONS')
            return 'GAPPED', flags
        if first > required_first:
            flags.append('MISSING_HISTORY_AT_WINDOW_START')
            if listing_date is None:
                return 'UNVERIFIED', flags
            flags.append('HISTORY_START_NOT_EXPLAINED_BY_LISTING')
            return 'GAPPED', flags
        flags.append('MISSING_EXPECTED_SESSIONS')
        return 'GAPPED', flags
    if not calendar_declared or not calendar_complete:
        flags.append('CALENDAR_COVERAGE_UNVERIFIED')
        return 'UNVERIFIED', flags
    if not history_start_anchored:
        flags.append('HISTORY_START_UNVERIFIED')
        return 'UNVERIFIED', flags
    if listing_date and start and listing_date > start:
        return 'PARTIAL', ['SHORTER_HISTORY_CONFIRMED_BY_LISTING_DATE']
    if last < target:
        return 'UNVERIFIED', ['LATEST_OBSERVATION_BEFORE_TARGET']
    return 'FULL', flags


def scan(manifest, base_dir='.', as_of=None, lookback_years=None):
    """Calculate every supplied instrument and summarize statuses."""
    requested = as_of or manifest.get('as_of') or manifest.get('completed_through')
    if not requested:
        raise ValueError('supply as_of or a trusted completed_through date')
    requested_day = day(requested)
    if manifest.get('completed_through') and requested_day > day(manifest['completed_through']):
        raise ValueError('as_of exceeds declared completed_through')
    if manifest.get('holding_days') is not None:
        raise ValueError(
            'holding_days is not a supported parameter; HPLR is fixed at 60 trading days'
        )
    years = (
        lookback_years if lookback_years is not None
        else manifest.get('lookback_years')
    )
    specs = manifest.get('instruments')
    if not isinstance(specs, list) or not specs or any(not isinstance(item, dict) for item in specs):
        raise ValueError('instruments must be a nonempty list of objects')
    symbols = [item.get('symbol') for item in specs]
    if any(not isinstance(symbol, str) or not symbol for symbol in symbols):
        raise ValueError('instrument symbols must be nonempty strings')
    if len(set(symbols)) != len(symbols):
        raise ValueError('instrument symbols must be unique')

    results = [
        calculate(item, requested, years, base_dir=base_dir)
        for item in specs
    ]
    return {
        'engine_version': ENGINE_VERSION,
        'profile_version': PROFILE_VERSION,
        'requested_as_of': requested_day.isoformat(),
        'lookback_years': years,
        'holding_period_trading_days': HPLR_HORIZON_DAYS,
        'summary': {
            'total': len(results),
            'calculable': sum(
                result['calculation_status'] == 'OK' for result in results
            ),
            'all_metrics_defined': sum(
                not result['undefined_metrics'] for result in results
            ),
            'data_quality_counts': {
                status: sum(result['data_quality_status'] == status for result in results)
                for status in QUALITY_STATUSES
            },
            'calculation_status_counts': {
                status: sum(result['calculation_status'] == status for result in results)
                for status in CALCULATION_STATUSES
            },
        },
        'results': results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True, type=Path)
    parser.add_argument('--as-of')
    parser.add_argument('--lookback-years', type=int)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    try:
        manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
        result = scan(
            manifest,
            base_dir=args.manifest.parent,
            as_of=args.as_of,
            lookback_years=args.lookback_years,
        )
        output = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(output, encoding='utf-8')
        else:
            print(output, end='')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(2, f'error: {exc}\n')


if __name__ == '__main__':
    main()
