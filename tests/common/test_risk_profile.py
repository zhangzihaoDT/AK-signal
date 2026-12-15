import csv
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.common.indicators.risk_profile import (  # noqa: E402
    ENGINE_VERSION,
    HPLR_HORIZON_DAYS,
    PROFILE_VERSION,
    calculate,
    day,
    minus_years,
    scan,
)


class RiskProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.days = [
            '2026-01-05', '2026-01-06', '2026-01-07', '2026-01-08', '2026-01-09',
            '2026-01-12', '2026-01-13', '2026-01-14', '2026-01-15', '2026-01-16',
        ]
        self.target = self.days[-1]
        self.spec = dict(
            symbol='ETF_A',
            price_basis='adjusted_etf_close',
            adjustment_method='qfq',
            source='synthetic_fixture',
            source_endpoint='fixture_csv',
            prices_csv='prices.csv',
            calendar_csv='calendar.csv',
            calendar_start=self.days[0],
            calendar_end=self.target,
            source_window_start=self.days[0],
            point_in_time_verified=True,
        )
        self.use_series([100, 120, 90, 110, 120, 100, 80, 130, 125, 135])

    def write(self, name, headers, data):
        with (self.root / name).open('w', newline='', encoding='utf-8') as stream:
            writer = csv.writer(stream)
            writer.writerow(headers)
            writer.writerows(data)

    def prices(self, values, filename='prices.csv', dates=None, methods=None, basis=None):
        dates = dates or self.days[:len(values)]
        methods = methods or ['qfq'] * len(values)
        basis = basis or ['adjusted_etf_close'] * len(values)
        self.write(
            filename,
            ['trade_date', 'close', 'series_price_basis', 'adjustment_method'],
            [
                [d, value, b, method]
                for d, value, b, method in zip(dates, values, basis, methods)
            ],
        )

    def use_series(self, values, dates=None, methods=None, basis=None):
        dates = dates or self.days[:len(values)]
        self.days = dates
        self.target = dates[-1]
        self.write('calendar.csv', ['trade_date'], [[value] for value in dates])
        self.prices(values, dates=dates, methods=methods, basis=basis)
        self.spec.update(
            calendar_start=dates[0],
            calendar_end=dates[-1],
            source_window_start=dates[0],
        )

    def calc(self, **overrides):
        spec = dict(self.spec, **overrides)
        lookback_years = spec.pop('_lookback_years', None)
        target = spec.pop('_target', self.target)
        return calculate(spec, target, lookback_years, base_dir=self.root)

    def test_formula_values_and_details(self):
        result = self.calc()
        self.assertEqual(result['algorithm_version'], ENGINE_VERSION)
        self.assertEqual(result['profile_version'], PROFILE_VERSION)
        self.assertEqual(result['algorithm_version'], '1.3.0')
        self.assertEqual(result['holding_period_trading_days'], HPLR_HORIZON_DAYS)
        self.assertEqual(result['calculation_status'], 'OK')
        self.assertEqual(result['data_quality_status'], 'FULL')
        metrics = result['metrics']
        self.assertEqual(
            list(metrics),
            [
                'max_drawdown',
                'down_day_ratio',
                'longest_drawdown_duration_trading_days',
                'rolling_holding_loss_ratio',
            ],
        )
        self.assertNotIn('time_under_water_ratio', metrics)
        self.assertAlmostEqual(metrics['max_drawdown'], 1 / 3)
        self.assertEqual(metrics['longest_drawdown_duration_trading_days'], 3)
        self.assertAlmostEqual(metrics['down_day_ratio'], 4 / 9)
        self.assertIsNone(metrics['rolling_holding_loss_ratio'])
        details = result['details']
        self.assertNotIn('underwater_observations', details)
        self.assertEqual(details['max_drawdown_peak_date'], '2026-01-09')
        self.assertEqual(details['max_drawdown_trough_date'], '2026-01-13')
        self.assertEqual(details['drawdown_episode_count'], 3)
        self.assertEqual(details['longest_drawdown_peak_date'], '2026-01-06')
        self.assertEqual(details['longest_drawdown_recovery_date'], '2026-01-09')
        self.assertEqual(details['longest_drawdown_duration_calendar_days'], 3)
        self.assertFalse(details['longest_drawdown_ongoing'])
        self.assertEqual(details['return_observations'], 9)
        self.assertEqual(details['down_observations'], 4)
        self.assertEqual(details['holding_window_count'], 0)
        self.assertIsNone(details['loss_window_count'])
        self.assertEqual(result['undefined_metrics'], ['rolling_holding_loss_ratio'])
        self.assertTrue(any('HPLR-40D' in item for item in result['warnings']))
        self.assertEqual(result['n_observations'], 10)
        self.assertEqual(result['window_mode'], 'full_history')
        self.assertIsNone(result['lookback_years'])
        json.dumps(result, allow_nan=False)

    def test_flat_or_monotonic_series_has_zero_risk_profile_metrics(self):
        self.use_series([100, 100, 110, 120])
        result = self.calc()
        metrics = result['metrics']
        self.assertEqual(metrics['max_drawdown'], 0.0)
        self.assertEqual(metrics['longest_drawdown_duration_trading_days'], 0)
        self.assertEqual(metrics['down_day_ratio'], 0.0)
        self.assertIsNone(metrics['rolling_holding_loss_ratio'])
        self.assertNotIn('time_under_water_ratio', metrics)
        self.assertEqual(result['data_quality_status'], 'FULL')
        self.assertEqual(result['details']['drawdown_episode_count'], 0)
        self.assertIsNone(result['details']['max_drawdown_peak_date'])
        self.assertIsNone(result['details']['max_drawdown_trough_date'])
        self.assertIsNone(result['details']['longest_drawdown_peak_date'])
        self.assertIsNone(result['details']['longest_drawdown_recovery_date'])
        self.assertFalse(result['details']['longest_drawdown_ongoing'])

    def test_ongoing_longest_drawdown_is_right_censored(self):
        self.use_series([100, 120, 110, 100])
        result = self.calc()
        details = result['details']
        self.assertEqual(result['metrics']['longest_drawdown_duration_trading_days'], 2)
        self.assertEqual(details['longest_drawdown_peak_date'], '2026-01-06')
        self.assertIsNone(details['longest_drawdown_recovery_date'])
        self.assertEqual(details['longest_drawdown_duration_calendar_days'], 2)
        self.assertTrue(details['longest_drawdown_ongoing'])
        self.assertAlmostEqual(result['metrics']['max_drawdown'], 20 / 120)
        self.assertAlmostEqual(result['metrics']['down_day_ratio'], 2 / 3)

    def test_hplr_fixed_40d_window_and_insufficient_history(self):
        self.use_series([100, 110, 90])
        result = self.calc()
        self.assertEqual(result['calculation_status'], 'OK')
        self.assertIsNone(result['metrics']['rolling_holding_loss_ratio'])
        self.assertIn('rolling_holding_loss_ratio', result['undefined_metrics'])
        self.assertEqual(result['details']['holding_window_count'], 0)
        self.assertIsNone(result['details']['loss_window_count'])
        self.assertTrue(any('HPLR-40D' in item for item in result['warnings']))

        self.prices([100], filename='single.csv', dates=[self.target])
        single = self.calc(prices_csv='single.csv')
        self.assertEqual(single['calculation_status'], 'INSUFFICIENT_HISTORY')
        self.assertTrue(all(value is None for value in single['metrics'].values()))
        self.assertEqual(single['undefined_metrics'], list(single['metrics']))

    def test_hplr_is_fixed_40_trading_days(self):
        base = date(2025, 1, 1)
        dates = [(base + timedelta(days=index)).isoformat() for index in range(44)]
        values = ['100'] * 44
        values[40:44] = ['90', '110', '100', '95']
        self.write('long_calendar.csv', ['trade_date'], [[value] for value in dates])
        self.prices(
            values,
            filename='long_prices.csv',
            dates=dates,
        )
        spec = dict(
            self.spec,
            prices_csv='long_prices.csv',
            calendar_csv='long_calendar.csv',
            calendar_start=dates[0],
            calendar_end=dates[-1],
            source_window_start=dates[0],
        )
        result = calculate(spec, dates[-1], None, base_dir=self.root)
        self.assertEqual(result['holding_period_trading_days'], 40)
        self.assertEqual(result['details']['holding_window_count'], 4)
        self.assertEqual(result['details']['loss_window_count'], 2)
        self.assertEqual(result['metrics']['rolling_holding_loss_ratio'], 0.5)
        self.assertEqual(result['undefined_metrics'], [])
        with self.assertRaises(TypeError):
            calculate(spec, dates[-1], None, 40, self.root)
        self.assertEqual(
            self.calc(holding_days=40)['calculation_status'], 'INVALID_DATA'
        )

    def test_price_scaling_invariance(self):
        baseline = self.calc()['metrics']
        self.use_series([
            value * 3.7
            for value in [100, 120, 90, 110, 120, 100, 80, 130, 125, 135]
        ])
        scaled = self.calc()['metrics']
        for name in baseline:
            if baseline[name] is None:
                self.assertIsNone(scaled[name])
            else:
                self.assertAlmostEqual(baseline[name], scaled[name], places=12)

    def test_future_and_outside_window_prices_are_ignored(self):
        first = self.calc(_lookback_years=1)
        with (self.root / 'prices.csv').open('a', encoding='utf-8') as stream:
            stream.write('2026-01-19,9999,adjusted_etf_close,qfq\n')
            stream.write('2025-01-01,1,adjusted_etf_close,qfq\n')
        second = self.calc(_lookback_years=1)
        self.assertEqual(first['metrics'], second['metrics'])
        self.assertEqual(first['n_observations'], second['n_observations'])

    def test_lookback_window_limits_observations(self):
        days = ['2024-11-27', '2025-06-02', '2025-10-01', '2026-11-27']
        self.use_series([100, 200, 120, 150], dates=days)
        result = self.calc(_lookback_years=1)
        self.assertEqual(result['window_mode'], 'lookback')
        self.assertEqual(result['lookback_years'], 1)
        self.assertEqual(result['window_start'], '2025-11-27')
        self.assertEqual(result['effective_window_start'], '2026-11-27')
        self.assertEqual(result['n_observations'], 1)
        self.assertEqual(result['calculation_status'], 'INSUFFICIENT_HISTORY')
        self.assertEqual(result['data_quality_status'], 'FULL')

    def test_short_listing_history_is_partial(self):
        days = ['2024-11-27', '2025-06-02', '2025-12-01', '2026-11-27']
        self.write('calendar.csv', ['trade_date'], [[d] for d in days])
        self.prices([100, 200, 120, 150], dates=days[1:])
        self.spec.update(
            calendar_start=days[0],
            calendar_end=days[-1],
            source_window_start=days[0],
            listing_date=days[1],
            listing_date_verified=True,
            history_start_reason='listing',
        )
        result = calculate(self.spec, days[-1], 2, base_dir=self.root)
        self.assertEqual(result['calculation_status'], 'OK')
        self.assertEqual(result['data_quality_status'], 'PARTIAL')
        self.assertEqual(result['effective_window_start'], days[1])
        self.assertEqual(result['history_start_reason'], 'listing')

    def test_quality_statuses(self):
        no_calendar = self.calc(
            calendar_csv=None, calendar_start=None, calendar_end=None,
        )
        self.assertEqual(no_calendar['calculation_status'], 'OK')
        self.assertEqual(no_calendar['data_quality_status'], 'UNVERIFIED')
        self.assertIn('CALENDAR_COVERAGE_UNVERIFIED', no_calendar['data_quality_flags'])

        unanchored = self.calc(source_window_start=None, listing_date=None)
        self.assertEqual(unanchored['data_quality_status'], 'UNVERIFIED')
        self.assertIn('HISTORY_START_UNVERIFIED', unanchored['data_quality_flags'])

        # Interior gap is flagged but values remain available.
        gap_days = [d for d in self.days if d != self.days[8]]
        gap_values = [v for i, v in enumerate(
            [100, 120, 90, 110, 120, 100, 80, 130, 125, 135]
        ) if i != 8]
        self.prices(gap_values, dates=gap_days)
        gapped = self.calc()
        self.assertEqual(gapped['calculation_status'], 'OK')
        self.assertEqual(gapped['data_quality_status'], 'GAPPED')
        self.assertEqual(gapped['missing_dates'], [self.days[8]])
        self.assertEqual(gapped['n_observations'], 9)

        self.prices([100, 120, 90, 110, 120, 100, 80, 130, 125],
                    dates=self.days[:-1])
        stale = self.calc()
        self.assertEqual(stale['calculation_status'], 'STALE')
        self.assertEqual(stale['n_observations'], 9)

    def test_truncated_collection_is_not_unverified(self):
        days = ['2024-11-27', '2025-06-02', '2025-12-01', '2026-11-27']
        self.write('calendar.csv', ['trade_date'], [[d] for d in days])
        self.prices([100, 200, 120, 150], dates=days[1:])
        spec = dict(
            self.spec,
            calendar_start=days[0],
            calendar_end=days[-1],
            source_window_start=days[1],
        )
        truncated = calculate(spec, days[-1], 2, base_dir=self.root)
        self.assertEqual(truncated['calculation_status'], 'OK')
        self.assertEqual(truncated['data_quality_status'], 'TRUNCATED')
        self.assertIn('SOURCE_TRUNCATED', truncated['data_quality_flags'])

        missing_all = calculate(
            dict(spec, prices_csv='empty.csv'), days[-1], 2, base_dir=self.root
        )
        self.prices([], filename='empty.csv', dates=[])
        missing_all = calculate(
            dict(spec, prices_csv='empty.csv'), days[-1], 2, base_dir=self.root
        )
        self.assertEqual(missing_all['calculation_status'], 'UNAVAILABLE')
        self.assertEqual(missing_all['data_quality_status'], 'UNAVAILABLE')

    def test_weekend_mapping_and_leap_year_window(self):
        days = ['2024-02-29', '2025-02-27', '2025-02-28']
        self.use_series([100, 120, 110], dates=days)
        mapped = self.calc(
            _lookback_years=1, _target='2025-03-01', calendar_end='2025-03-01',
        )
        self.assertEqual(mapped['as_of'], days[-1])
        self.assertEqual(mapped['window_start'], '2024-02-28')
        self.assertEqual(str(minus_years(day('2024-02-29'), 1)), '2023-02-28')
        self.assertIn('requested date mapped to previous calendar session', mapped['warnings'])

    def test_invalid_inputs_and_price_basis_requirements(self):
        for basis in ('unadjusted_close', 'price_index', 'total_return_index'):
            result = self.calc(price_basis=basis)
            self.assertEqual(result['calculation_status'], 'INVALID_DATA')
            self.assertEqual(result['data_quality_status'], 'INVALID_DATA')

        benchmark = self.calc(series_mode='benchmark')
        self.assertEqual(benchmark['calculation_status'], 'INVALID_DATA')

        self.use_series([100, 200, 300], basis=['unadjusted_close'] * 3)
        self.assertEqual(self.calc()['calculation_status'], 'INVALID_DATA')

        self.use_series([100, 200, 300], methods=['qfq', 'hfq', 'qfq'])
        self.assertEqual(self.calc()['calculation_status'], 'INVALID_DATA')

        for value in ('0', '-1', 'NaN', 'Infinity', 'bad'):
            with self.subTest(value=value):
                self.use_series([100, 200, value])
                self.assertEqual(self.calc()['calculation_status'], 'INVALID_DATA')

    def test_duplicate_prices_and_missing_required_inputs(self):
        with (self.root / 'prices.csv').open('a', encoding='utf-8') as stream:
            stream.write(f'{self.target},135.00,adjusted_etf_close,qfq\n')
        self.assertEqual(self.calc()['n_observations'], 10)
        with (self.root / 'prices.csv').open('a', encoding='utf-8') as stream:
            stream.write(f'{self.target},136.00,adjusted_etf_close,qfq\n')
        self.assertEqual(self.calc()['calculation_status'], 'INVALID_DATA')
        self.assertEqual(
            self.calc(symbol='', prices_csv=None)['calculation_status'], 'UNAVAILABLE'
        )

        values = [100, 120, 90, 110, 120, 100, 80, 130, 125, 135]
        self.use_series(values)
        missing_meta = self.calc(source=None)
        self.assertEqual(missing_meta['calculation_status'], 'OK')
        self.assertEqual(missing_meta['data_quality_status'], 'UNVERIFIED')
        self.assertIn('SOURCE_UNDECLARED', missing_meta['data_quality_flags'])
        self.write(
            'no_method.csv',
            ['trade_date', 'close', 'series_price_basis'],
            [[d, value, 'adjusted_etf_close'] for d, value in zip(self.days, values)],
        )
        missing_method = self.calc(
            prices_csv='no_method.csv', adjustment_method=None,
        )
        self.assertEqual(missing_method['calculation_status'], 'OK')
        self.assertEqual(missing_method['data_quality_status'], 'UNVERIFIED')
        self.assertIn('ADJUSTMENT_METHOD_UNDECLARED', missing_method['data_quality_flags'])

    def test_scan_and_cli(self):
        manifest = dict(
            as_of=self.target,
            completed_through=self.target,
            instruments=[
                dict(self.spec, symbol='ETF_A'),
                dict(
                    self.spec, symbol='ETF_B', calendar_csv=None,
                    calendar_start=None, calendar_end=None,
                ),
            ],
        )
        result = scan(manifest, self.root)
        self.assertEqual(result['engine_version'], ENGINE_VERSION)
        self.assertEqual(result['profile_version'], PROFILE_VERSION)
        self.assertEqual(result['holding_period_trading_days'], 40)
        self.assertEqual(result['summary']['total'], 2)
        self.assertEqual(result['summary']['calculable'], 2)
        self.assertEqual(result['summary']['data_quality_counts']['FULL'], 1)
        self.assertEqual(result['summary']['data_quality_counts']['UNVERIFIED'], 1)
        with self.assertRaises(ValueError):
            scan(manifest, self.root, as_of='2026-01-19')
        with self.assertRaises(ValueError):
            scan(dict(manifest, holding_days=2), self.root)
        with self.assertRaises(TypeError):
            scan(manifest, self.root, holding_days=0)

        manifest_path = self.root / 'manifest.json'
        manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
        output = self.root / 'out.json'
        subprocess.run(
            [
                sys.executable,
                str(ROOT / '.agents/skills/etf-risk-profile/scripts/calculate.py'),
                '--manifest', str(manifest_path), '--output', str(output),
            ],
            check=True,
        )
        cli_result = json.loads(output.read_text(encoding='utf-8'))
        self.assertAlmostEqual(
            cli_result['results'][0]['metrics']['max_drawdown'], 1 / 3
        )
        self.assertEqual(cli_result['summary']['total'], 2)


if __name__ == '__main__':
    unittest.main()
