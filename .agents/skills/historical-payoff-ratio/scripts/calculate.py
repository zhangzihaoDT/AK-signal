#!/usr/bin/env python3
"""Deterministic ETF Historical Payoff Ratio engine; Python 3.10+, stdlib only."""
from __future__ import annotations

import argparse
import calendar
import csv
import json
import math
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path

DEFAULT_LOOKBACK_YEARS = 2
ENGINE_VERSION = '1.4.1'
CALCULABLE = {'OK', 'AT_HIGH', 'AT_LOW'}
QUALITY_STATUSES = (
    'FULL', 'PARTIAL', 'TRUNCATED', 'GAPPED', 'UNVERIFIED',
    'UNAVAILABLE', 'INVALID_DATA',
)
ALLOWED_BASES = {
    'etf': {'adjusted_etf_close'},
    'benchmark': {'price_index', 'total_return_index'},
}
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


def _empty_result(spec, requested, years):
    mode = spec.get('series_mode', 'etf')
    basis = _basis(spec.get(
        'price_basis',
        'adjusted_etf_close' if mode == 'etf' else 'price_index',
    ))
    return dict(
        algorithm_version=ENGINE_VERSION,
        symbol=spec.get('symbol'),
        requested_as_of=requested.isoformat(),
        as_of=None,
        lookback_years=years,
        window_start=None,
        window_end=None,
        effective_window_start=None,
        effective_window_end=None,
        effective_lookback_days=None,
        effective_lookback_years=None,
        series_mode=mode,
        price_basis=basis,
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
        current_close=None,
        window_high=None,
        window_high_date=None,
        window_low=None,
        window_low_date=None,
        hpr=None,
        calculation_status='UNAVAILABLE',
        data_quality_status='UNAVAILABLE',
        data_quality_flags=[],
        comparison_group=spec.get('comparison_group'),
        rank=None,
        warnings=[],
    )


def calculate(spec, requested_as_of, lookback_years=DEFAULT_LOOKBACK_YEARS, base_dir='.'):
    """Calculate HPR from one explicitly declared price series."""
    requested = day(requested_as_of)
    if type(lookback_years) is not int or lookback_years < 1:
        raise ValueError('lookback_years must be a positive integer')
    if not isinstance(spec, dict):
        raise ValueError('instrument spec must be an object')

    result = _empty_result(spec, requested, lookback_years)

    def stop(calc_status, message, quality=None):
        result['calculation_status'] = calc_status
        if quality:
            result['data_quality_status'] = quality
        result['warnings'].append(message)
        return result

    symbol = result['symbol']
    mode = result['series_mode']
    basis = result['price_basis']
    if not isinstance(symbol, str) or not symbol.strip() or not spec.get('prices_csv'):
        return stop('UNAVAILABLE', 'symbol and prices_csv are required', 'UNAVAILABLE')
    if mode not in ALLOWED_BASES:
        return stop('INVALID_DATA', 'series_mode must be etf or benchmark', 'INVALID_DATA')
    if basis not in ALLOWED_BASES[mode]:
        return stop(
            'INVALID_DATA',
            f'incompatible price_basis {basis!r} for series_mode {mode!r}',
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

        start = minus_years(target, lookback_years)
        result.update(
            as_of=target.isoformat(),
            window_start=start.isoformat(),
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
        expected_start = max(start, listing_date) if listing_date else start
        result['listing_date'] = (
            listing_date_declared.isoformat() if listing_date_declared else None
        )
        result['listing_date_verified'] = listing_date_verified
        result['source_window_start'] = source_start.isoformat() if source_start else None

        prices = {}
        row_basis_values = set()
        row_adjustments = set()
        for row in rows(base_dir / spec['prices_csv']):
            trade_date = day(row['trade_date'])
            if trade_date < start or trade_date > target:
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
        if prices:
            first, last = min(prices), max(prices)
            result.update(
                first_observed_date=first.isoformat(),
                last_observed_date=last.isoformat(),
                effective_window_start=first.isoformat(),
                effective_window_end=last.isoformat(),
                effective_lookback_days=(last - first).days + 1,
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
                calendar_start <= start and target <= calendar_end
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
            start=start,
            target=target,
            expected_start=expected_start,
            source_start=source_start,
            listing_date=listing_date,
            first=min(prices) if prices else None,
            last=max(prices) if prices else None,
            sessions=sessions,
            calendar_complete=calendar_complete,
            expected=expected,
            missing=missing,
        )
        if not result['source']:
            flags.append('SOURCE_UNDECLARED')
            if quality in {'FULL', 'PARTIAL'}:
                quality = 'UNVERIFIED'
        if mode == 'etf' and not result['adjustment_method']:
            flags.append('ADJUSTMENT_METHOD_UNDECLARED')
            if quality in {'FULL', 'PARTIAL'}:
                quality = 'UNVERIFIED'
        result['data_quality_status'] = quality
        result['data_quality_flags'].extend(
            flag for flag in flags if flag not in result['data_quality_flags']
        )
        if target != requested:
            result['warnings'].append('requested date mapped to previous calendar session')
        if not calendar_complete:
            result['warnings'].append('full-window trading-calendar coverage not verified')
        required_first = min(expected) if expected else expected_start
        if source_start and source_start > required_first:
            result['warnings'].append(
                'source collection began after the required history start'
            )
        if listing_date and listing_date > start:
            result['warnings'].append('history window shortened by declared listing date')
        elif listing_date_declared and not listing_date_verified:
            result['warnings'].append('declared listing date is unverified and not used for coverage')

        if target not in prices:
            if prices:
                return stop('STALE', 'target-session close missing')
            return stop('UNAVAILABLE', 'no prices in requested window')

        p, high, low = prices[target], max(prices.values()), min(prices.values())
        result.update(
            current_close=float(p),
            window_high=float(high),
            window_high_date=max(d for d, value in prices.items() if value == high).isoformat(),
            window_low=float(low),
            window_low_date=max(d for d, value in prices.items() if value == low).isoformat(),
        )

        if high == low:
            result['calculation_status'] = 'FLAT_RANGE'
        elif p == low:
            result['calculation_status'] = 'AT_LOW'
        elif p == high:
            result.update(hpr=0.0, calculation_status='AT_HIGH')
        else:
            with localcontext() as context:
                context.prec = 50
                ratio = float((high - p) / (p - low))
            if not math.isfinite(ratio) or ratio == 0:
                raise ValueError('HPR outside supported JSON numeric range')
            result.update(hpr=ratio, calculation_status='OK')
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


def rows_calendar(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or 'trade_date' not in reader.fieldnames:
            raise ValueError('calendar CSV requires trade_date')
        yield from reader


def _data_quality(
    *, start, target, expected_start, source_start, listing_date, first, last,
    sessions, calendar_complete, expected, missing,
):
    flags = []
    # Compare with the first required session, not a weekend/holiday boundary.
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
    if not calendar_complete:
        flags.append('CALENDAR_COVERAGE_UNVERIFIED')
        return 'UNVERIFIED', flags
    if listing_date and listing_date > start:
        return 'PARTIAL', ['SHORTER_HISTORY_CONFIRMED_BY_LISTING_DATE']
    # A complete expected-session set with zero missing dates proves coverage.
    if last < target:
        return 'UNVERIFIED', ['LATEST_OBSERVATION_BEFORE_TARGET']
    return 'FULL', flags


def scan(
    manifest, base_dir='.', as_of=None, lookback_years=None,
):
    """Calculate every supplied instrument and rank all mathematically valid results."""
    requested = as_of or manifest.get('as_of') or manifest.get('completed_through')
    if not requested:
        raise ValueError('supply as_of or a trusted completed_through date')
    requested_day = day(requested)
    if manifest.get('completed_through') and requested_day > day(manifest['completed_through']):
        raise ValueError('as_of exceeds declared completed_through')
    years = lookback_years if lookback_years is not None else manifest.get(
        'lookback_years', DEFAULT_LOOKBACK_YEARS
    )
    specs = manifest.get('instruments')
    if not isinstance(specs, list) or not specs or any(not isinstance(item, dict) for item in specs):
        raise ValueError('instruments must be a nonempty list of objects')
    symbols = [item.get('symbol') for item in specs]
    if any(not isinstance(symbol, str) or not symbol for symbol in symbols):
        raise ValueError('instrument symbols must be nonempty strings')
    if len(set(symbols)) != len(symbols):
        raise ValueError('instrument symbols must be unique')

    results = [calculate(item, requested, years, base_dir) for item in specs]
    groups = defaultdict(list)
    for result in results:
        if result['calculation_status'] not in CALCULABLE:
            continue
        key = (
            result['as_of'], result['lookback_years'],
            result['series_mode'], result['price_basis'],
            result['adjustment_method'],
        )
        groups[key].append(result)
    for group in groups.values():
        group.sort(
            key=lambda result: (
                result['calculation_status'] != 'AT_LOW',
                -(result['hpr'] or 0),
                result['symbol'],
            )
        )
        for rank, result in enumerate(group, 1):
            result['rank'] = rank

    status_names = ('OK', 'AT_HIGH', 'AT_LOW', 'FLAT_RANGE', 'STALE', 'INVALID_DATA', 'UNAVAILABLE')
    return {
        'engine_version': ENGINE_VERSION,
        'requested_as_of': requested_day.isoformat(),
        'lookback_years': years,
        'summary': {
            'total': len(results),
            'calculable': sum(result['calculation_status'] in CALCULABLE for result in results),
            'finite_hpr': sum(result['hpr'] is not None for result in results),
            'ranked': sum(result['rank'] is not None for result in results),
            'data_quality_counts': {
                status: sum(result['data_quality_status'] == status for result in results)
                for status in QUALITY_STATUSES
            },
            'calculation_status_counts': {
                status: sum(result['calculation_status'] == status for result in results)
                for status in status_names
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
