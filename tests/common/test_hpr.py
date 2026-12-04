import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.common.indicators.hpr import calculate, day, minus_years, scan


class HPRTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.days = ['2024-11-27', '2025-06-02', '2026-11-27']
        self.target = self.days[-1]
        self.write('calendar.csv', ['trade_date'], [[value] for value in self.days])
        self.spec = dict(
            symbol='ETF_A',
            source='synthetic_fixture',
            source_endpoint='fixture',
            series_mode='etf',
            price_basis='adjusted_etf_close',
            adjustment_method='qfq',
            prices_csv='prices.csv',
            calendar_csv='calendar.csv',
            calendar_start=self.days[0],
            calendar_end=self.target,
            source_window_start=self.days[0],
            point_in_time_verified=True,
        )

    def write(self, name, headers, data):
        with (self.root / name).open('w', newline='', encoding='utf-8') as stream:
            writer = csv.writer(stream)
            writer.writerow(headers)
            writer.writerows(data)

    def calendar(self, days):
        self.write('calendar.csv', ['trade_date'], [[value] for value in days])
        self.spec.update(
            calendar_start=self.days[0],
            calendar_end=self.target,
        )

    def prices(self, values, filename='prices.csv', dates=None, methods=None):
        dates = dates or self.days
        methods = methods or ['qfq'] * len(values)
        self.write(
            filename,
            ['trade_date', 'close', 'series_price_basis', 'adjustment_method'],
            [[d, value, 'adjusted_etf_close', method]
             for d, value, method in zip(dates, values, methods)],
        )

    def calc(self, values=None, **kwargs):
        if values is not None:
            self.prices(values)
        spec = dict(self.spec, **kwargs)
        return calculate(spec, self.target, 2, self.root)

    def test_formula_and_boundaries(self):
        for p, expected, status in [
            (120, 4, 'OK'), (150, 1, 'OK'), (180, .25, 'OK'),
            (200, 0, 'AT_HIGH'), (100, None, 'AT_LOW'),
        ]:
            with self.subTest(p=p):
                result = self.calc([100, 200, p])
                self.assertEqual((result['hpr'], result['calculation_status']), (expected, status))
                self.assertEqual(result['data_quality_status'], 'FULL')
        result = self.calc([100, 100, 100])
        self.assertEqual((result['hpr'], result['calculation_status']), (None, 'FLAT_RANGE'))
        json.dumps(result, allow_nan=False)

    def test_default_is_two_years_without_mapping_requirements(self):
        self.prices([100, 200, 120])
        result = calculate(self.spec, self.target, base_dir=self.root)
        self.assertEqual(result['algorithm_version'], '1.4.1')
        self.assertEqual(result['lookback_years'], 2)
        self.assertEqual(result['calculation_status'], 'OK')
        self.assertNotIn('benchmark_id', result)

    def test_scale_and_monotonicity(self):
        self.assertEqual(self.calc([100, 200, 120])['hpr'], self.calc([300, 600, 360])['hpr'])
        self.assertGreater(self.calc([100, 200, 120])['hpr'], self.calc([100, 200, 180])['hpr'])

    def test_future_and_outside_window_prices_are_ignored(self):
        self.prices([100, 200, 120])
        first = self.calc()
        with (self.root / 'prices.csv').open('a', encoding='utf-8') as stream:
            stream.write(f'2026-11-28,9999,adjusted_etf_close,qfq\n2024-11-26,1,adjusted_etf_close,qfq\n')
        second = self.calc()
        self.assertEqual(first['hpr'], second['hpr'])
        self.assertEqual(first['n_observations'], second['n_observations'])

    def test_non_session_maps_to_previous_session(self):
        self.prices([100, 200, 120])
        spec = dict(self.spec, calendar_end='2026-11-28')
        result = calculate(spec, '2026-11-28', 2, self.root)
        self.assertEqual(result['as_of'], self.target)
        self.assertEqual(result['hpr'], 4)

    def test_leap_year_window_start(self):
        self.assertEqual(str(minus_years(day('2024-02-29'), 1)), '2023-02-28')

    def test_duplicate_identical_and_conflicting_prices(self):
        self.prices([100, 200, 120])
        with (self.root / 'prices.csv').open('a', encoding='utf-8') as stream:
            stream.write(f'{self.target},120.00,adjusted_etf_close,qfq\n')
        result = self.calc()
        self.assertEqual(result['n_observations'], 3)
        with (self.root / 'prices.csv').open('a', encoding='utf-8') as stream:
            stream.write(f'{self.target},121,adjusted_etf_close,qfq\n')
        self.assertEqual(self.calc()['calculation_status'], 'INVALID_DATA')

    def test_invalid_price_values(self):
        for value in ['0', '-1', 'NaN', 'Infinity', 'bad']:
            with self.subTest(value=value):
                self.assertEqual(self.calc([100, 200, value])['calculation_status'], 'INVALID_DATA')

    def test_target_close_missing_is_stale_and_gap_is_reported(self):
        self.prices([100, 200], dates=self.days[:2])
        result = self.calc()
        self.assertEqual(result['calculation_status'], 'STALE')
        self.assertEqual(result['data_quality_status'], 'GAPPED')
        self.assertEqual(result['missing_dates'], [self.target])

    def test_short_listing_history_calculates_and_marks_partial(self):
        short_days = [self.days[0], self.days[1], '2025-12-01', self.target]
        self.calendar(short_days)
        listing = self.days[1]
        price_days = short_days[1:]
        self.prices([100, 200, 120], dates=price_days)
        spec = dict(
            self.spec,
            listing_date=listing,
            listing_date_verified=True,
            history_start_reason='listing',
        )
        result = calculate(spec, self.target, 2, self.root)
        self.assertEqual(result['hpr'], 4)
        self.assertEqual(result['calculation_status'], 'OK')
        self.assertEqual(result['data_quality_status'], 'PARTIAL')
        self.assertEqual(result['effective_window_start'], listing)
        self.assertEqual(result['effective_window_end'], self.target)
        self.assertEqual(result['n_observations'], 3)

    def test_late_collection_is_truncated_not_misclassified_as_listing(self):
        short_days = [self.days[0], self.days[1], '2025-12-01', self.target]
        self.calendar(short_days)
        self.prices([100, 200, 120], dates=short_days[1:])
        spec = dict(self.spec, source_window_start=self.days[1])
        result = calculate(spec, self.target, 2, self.root)
        self.assertEqual(result['calculation_status'], 'OK')
        self.assertEqual(result['data_quality_status'], 'TRUNCATED')
        self.assertIn('SOURCE_TRUNCATED', result['data_quality_flags'])

    def test_unexplained_short_history_is_not_called_listing_partial(self):
        short_days = [self.days[0], self.days[1], '2025-12-01', self.target]
        self.calendar(short_days)
        self.prices([100, 200, 120], dates=short_days[1:])
        spec = dict(
            self.spec,
            listing_date=self.days[1],
            listing_date_verified=False,
        )
        result = calculate(spec, self.target, 2, self.root)
        self.assertEqual(result['calculation_status'], 'OK')
        self.assertEqual(result['data_quality_status'], 'UNVERIFIED')
        self.assertEqual(result['window_start'], self.days[0])
        self.assertFalse(result['listing_date_verified'])

    def test_interior_gap_is_gapped_but_still_calculates(self):
        gap_days = [self.days[0], self.days[1], '2025-12-01', self.target]
        self.calendar(gap_days)
        self.prices([100, 200, 120], dates=[self.days[0], self.days[1], self.target])
        result = self.calc()
        self.assertEqual(result['calculation_status'], 'OK')
        self.assertEqual(result['data_quality_status'], 'GAPPED')
        self.assertEqual(result['missing_dates'], ['2025-12-01'])

    def test_weekend_window_start_is_full(self):
        days = ['2024-12-02', '2025-06-02', '2026-11-30']
        self.target = days[-1]
        self.write('calendar.csv', ['trade_date'], [[d] for d in days])
        self.spec.update(calendar_start='2024-11-30', calendar_end=self.target,
                         source_window_start=days[0])
        self.prices([100, 200, 120], dates=days)
        for listing in (None, '2024-10-14'):
            with self.subTest(listing=listing):
                result = self.calc(listing_date=listing, listing_date_verified=bool(listing))
                self.assertEqual(result['window_start'], '2024-11-30')
                self.assertEqual(result['effective_window_start'], days[0])
                self.assertEqual(result['data_quality_status'], 'FULL')
                self.assertEqual(result['missing_observations'], 0)
                self.assertEqual(result['hpr'], 4)
                self.assertNotIn('SOURCE_TRUNCATED', result['data_quality_flags'])

    def test_missing_first_session_is_not_masked_by_weekend(self):
        days = ['2024-12-02', '2025-06-02', '2025-12-01', '2026-11-30']
        self.target = days[-1]
        self.write('calendar.csv', ['trade_date'], [[d] for d in days])
        self.spec.update(calendar_start='2024-11-30', calendar_end=self.target,
                         source_window_start='2024-11-30', listing_date='2024-10-14',
                         listing_date_verified=True)
        self.prices([100, 200, 120], dates=days[1:])
        result = self.calc()
        self.assertEqual(result['data_quality_status'], 'GAPPED')
        self.assertEqual(result['missing_dates'], [days[0]])
        self.assertEqual(result['hpr'], 4)
        truncated = self.calc(source_window_start=days[1])
        self.assertEqual(truncated['data_quality_status'], 'TRUNCATED')

    def test_holiday_window_start_is_full(self):
        days = ['2024-10-08', '2025-06-02', '2026-10-01']
        # Use a synthetic target session to isolate the historical holiday boundary.
        self.target = days[-1]
        self.write('calendar.csv', ['trade_date'], [[d] for d in days])
        self.spec.update(calendar_start='2024-10-01', calendar_end=self.target,
                         source_window_start=days[0])
        self.prices([100, 200, 120], dates=days)
        result = self.calc()
        self.assertEqual(result['data_quality_status'], 'FULL')
        self.assertEqual(result['missing_observations'], 0)

    def test_unverified_calendar_does_not_block_calculation(self):
        self.prices([100, 200, 120])
        result = self.calc(calendar_csv=None, calendar_start=None, calendar_end=None)
        self.assertEqual(result['calculation_status'], 'OK')
        self.assertEqual(result['data_quality_status'], 'UNVERIFIED')
        self.assertEqual(result['hpr'], 4)

    def test_unadjusted_price_is_rejected(self):
        result = self.calc(price_basis='unadjusted_close')
        self.assertEqual(result['calculation_status'], 'INVALID_DATA')
        self.prices([100, 200, 120])
        with (self.root / 'prices.csv').open('w', newline='', encoding='utf-8') as stream:
            writer = csv.writer(stream)
            writer.writerow(['trade_date', 'close', 'series_price_basis'])
            writer.writerows([[d, v, 'unadjusted'] for d, v in zip(self.days, [100, 200, 120])])
        result = self.calc()
        self.assertEqual(result['calculation_status'], 'INVALID_DATA')
        self.assertEqual(result['n_observations'], 3)
        self.assertEqual(result['effective_window_start'], self.days[0])

    def test_mixed_adjustment_methods_are_rejected(self):
        self.prices([100, 200, 120], methods=['qfq', 'hfq', 'qfq'])
        result = self.calc()
        self.assertEqual(result['calculation_status'], 'INVALID_DATA')

    def test_benchmark_series_needs_no_mapping_verification(self):
        self.write('prices.csv', ['trade_date', 'close'], zip(self.days, [100, 200, 120]))
        spec = dict(
            self.spec, series_mode='benchmark', price_basis='price_index',
            adjustment_method=None, benchmark_id=None,
        )
        result = calculate(spec, self.target, 2, self.root)
        self.assertEqual(result['calculation_status'], 'OK')
        self.assertEqual(result['hpr'], 4)

    def test_all_valid_results_rank_even_with_different_quality(self):
        self.prices([100, 200, 120])
        self.prices([100, 200], filename='short.csv', dates=self.days[1:])
        specs = [
            dict(self.spec, symbol='FULL'),
            dict(
                self.spec, symbol='PARTIAL', prices_csv='short.csv',
                listing_date=self.days[1], source_window_start=self.days[0],
            ),
            dict(
                self.spec, symbol='UNVERIFIED', calendar_csv=None,
                calendar_start=None, calendar_end=None,
            ),
        ]
        result = scan({'as_of': self.target, 'instruments': specs}, self.root)
        ranks = {item['symbol']: item['rank'] for item in result['results']}
        self.assertEqual(set(ranks.values()), {1, 2, 3})
        self.assertEqual(result['summary']['ranked'], 3)

    def test_completed_date_guard(self):
        self.prices([100, 200, 120])
        manifest = dict(completed_through=self.target, instruments=[self.spec])
        self.assertEqual(scan(manifest, self.root)['results'][0]['hpr'], 4)
        with self.assertRaises(ValueError):
            scan(manifest, self.root, as_of='2026-11-28')

    def test_cli(self):
        self.prices([100, 200, 120])
        manifest = self.root / 'manifest.json'
        manifest.write_text(
            json.dumps(dict(as_of=self.target, instruments=[self.spec])),
            encoding='utf-8',
        )
        output = self.root / 'out.json'
        subprocess.run(
            [sys.executable, str(ROOT / '.agents' / 'skills' / 'historical-payoff-ratio'
                                 / 'scripts' / 'calculate.py'),
             '--manifest', str(manifest), '--output', str(output)],
            check=True,
        )
        result = json.loads(output.read_text(encoding='utf-8'))
        self.assertEqual(result['results'][0]['hpr'], 4)
        self.assertEqual(result['engine_version'], '1.4.1')
        self.assertEqual(result['lookback_years'], 2)


if __name__ == '__main__':
    unittest.main()
