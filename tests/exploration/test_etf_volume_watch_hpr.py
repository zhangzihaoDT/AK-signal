import hashlib
import json

import pandas as pd
import pytest

from scripts.exploration.etf_volume_watch import (
    TABLE_COLUMNS,
    add_hpr_columns,
    add_ma_deviations,
    load_hpr,
)


def test_ma_deviations_are_current_close_relative_to_each_average():
    result = pd.DataFrame({
        '现价': [110.0, 100.0],
        'MA30': [100.0, 100.0],
        'MA50': [90.0, 100.0],
        'MA200': [80.0, None],
    })

    add_ma_deviations(result)

    assert result.loc[0, '偏离MA30'] == pytest.approx(0.1)
    assert result.loc[0, '偏离MA50'] == pytest.approx(2 / 9)
    assert result.loc[0, '偏离MA200'] == pytest.approx(0.375)
    assert pd.isna(result.loc[1, '偏离MA200'])
    assert TABLE_COLUMNS == (
        '代码', 'ETF简称', '现价', '偏离MA30', '偏离MA50',
        '偏离MA200', '2年赔率', '分类子类',
    )


def test_missing_hpr_stays_unavailable_without_fallback():
    result = add_hpr_columns(pd.DataFrame({'代码': ['510300']}), {})

    assert pd.isna(result.loc[0, '2年赔率'])
    assert result.loc[0, '赔率状态'] == 'UNAVAILABLE'
    assert result.loc[0, '赔率数据质量'] == 'UNAVAILABLE'
    assert '缺少复权 ETF 行情 manifest' in result.loc[0, '赔率说明']


def test_missing_manifest_file_is_nonfatal(tmp_path):
    records, output = load_hpr(
        tmp_path / 'missing_manifest.json',
        pd.Timestamp('2026-11-30').date(),
        {'510300'},
    )

    assert records == {}
    assert output is None


def test_load_hpr_uses_two_year_adjusted_etf_manifest_without_benchmark(tmp_path):
    (tmp_path / 'calendar.csv').write_text(
        'trade_date\n2024-11-30\n2025-06-01\n2025-12-01\n2026-11-30\n',
        encoding='utf-8',
    )
    (tmp_path / 'prices.csv').write_text(
        'trade_date,close,series_price_basis,adjustment_method\n'
        '2024-11-30,100,adjusted_etf_close,qfq\n'
        '2025-06-01,200,adjusted_etf_close,qfq\n'
        '2025-12-01,150,adjusted_etf_close,qfq\n'
        '2026-11-30,120,adjusted_etf_close,qfq\n',
        encoding='utf-8',
    )
    manifest = {
        'as_of': '2026-11-30',
        'completed_through': '2026-11-30',
        'lookback_years': 2,
        'instruments': [{
            'symbol': '510300',
            'series_mode': 'etf',
            'price_basis': 'adjusted_etf_close',
            'adjustment_method': 'qfq',
            'source': 'test_fixture',
            'prices_csv': 'prices.csv',
            'calendar_csv': 'calendar.csv',
            'calendar_start': '2024-11-30',
            'calendar_end': '2026-11-30',
            'point_in_time_verified': True,
            'comparison_group': 'test_equity',
        }],
    }
    manifest_path = tmp_path / 'manifest.json'
    manifest_path.write_text(json.dumps(manifest), encoding='utf-8')

    records, output = load_hpr(manifest_path, pd.Timestamp('2026-11-30').date(), {'510300'})

    assert records['510300']['hpr'] == 4
    assert records['510300']['calculation_status'] == 'OK'
    assert records['510300']['data_quality_status'] == 'FULL'
    assert output['summary']['total'] == 1


def test_short_history_uses_available_prices_and_marks_partial(tmp_path):
    (tmp_path / 'calendar.csv').write_text(
        'trade_date\n2024-11-30\n2025-06-01\n2025-12-01\n2026-11-30\n',
        encoding='utf-8',
    )
    (tmp_path / 'prices.csv').write_text(
        'trade_date,close,series_price_basis,adjustment_method\n'
        '2025-06-01,100,adjusted_etf_close,qfq\n'
        '2025-12-01,200,adjusted_etf_close,qfq\n'
        '2026-11-30,120,adjusted_etf_close,qfq\n',
        encoding='utf-8',
    )
    manifest = {
        'as_of': '2026-11-30',
        'completed_through': '2026-11-30',
        'lookback_years': 2,
        'instruments': [{
            'symbol': '510300',
            'series_mode': 'etf',
            'price_basis': 'adjusted_etf_close',
            'adjustment_method': 'qfq',
            'source': 'test_fixture',
            'prices_csv': 'prices.csv',
            'calendar_csv': 'calendar.csv',
            'calendar_start': '2024-11-30',
            'calendar_end': '2026-11-30',
            'listing_date': '2025-06-01',
            'listing_date_verified': True,
            'source_window_start': '2024-11-30',
            'point_in_time_verified': True,
            'comparison_group': 'test_equity',
        }],
    }
    manifest_path = tmp_path / 'manifest.json'
    manifest_path.write_text(json.dumps(manifest), encoding='utf-8')

    records, _ = load_hpr(manifest_path, pd.Timestamp('2026-11-30').date(), {'510300'})

    assert records['510300']['hpr'] == 4
    assert records['510300']['calculation_status'] == 'OK'
    assert records['510300']['data_quality_status'] == 'PARTIAL'
    assert records['510300']['first_observed_date'] == '2025-06-01'


def test_load_hpr_rejects_unadjusted_etf_price(tmp_path):
    (tmp_path / 'calendar.csv').write_text(
        'trade_date\n2024-11-30\n2026-11-30\n', encoding='utf-8'
    )
    (tmp_path / 'prices.csv').write_text(
        'trade_date,close,series_price_basis\n'
        '2024-11-30,100,unadjusted\n2026-11-30,120,unadjusted\n',
        encoding='utf-8',
    )
    manifest = {
        'as_of': '2026-11-30',
        'completed_through': '2026-11-30',
        'lookback_years': 2,
        'instruments': [{
            'symbol': '510300',
            'series_mode': 'etf',
            'price_basis': 'unadjusted_close',
            'source': 'test_fixture',
            'prices_csv': 'prices.csv',
            'calendar_csv': 'calendar.csv',
            'calendar_start': '2024-11-30',
            'calendar_end': '2026-11-30',
            'point_in_time_verified': True,
        }],
    }
    manifest_path = tmp_path / 'manifest.json'
    manifest_path.write_text(json.dumps(manifest), encoding='utf-8')

    with pytest.raises(ValueError, match='价格口径无效'):
        load_hpr(manifest_path, pd.Timestamp('2026-11-30').date(), {'510300'})

def test_store_manifest_projects_full_market_to_cohort_and_checks_hash(tmp_path):
    target = pd.Timestamp('2026-11-30').date()
    calendar = tmp_path / 'sessions.csv'
    calendar.write_text('trade_date\n2024-12-02\n2025-06-02\n2026-11-30\n')
    instruments = []
    for code, suffix, exchange in [('510300', 'SH', 'SSE'), ('159680', 'SZ', 'SZSE')]:
        prices = tmp_path / f'{code}.{suffix}.qfq.csv'
        prices.write_text('trade_date,close,series_price_basis,adjustment_method\n'
                          '2024-12-02,100,adjusted_etf_close,qfq\n'
                          '2025-06-02,200,adjusted_etf_close,qfq\n'
                          '2026-11-30,120,adjusted_etf_close,qfq\n')
        instruments.append({
            'symbol': code, 'provider_symbol': f'{code}.{suffix}', 'exchange': exchange,
            'currency': 'CNY', 'series_mode': 'etf', 'price_basis': 'adjusted_etf_close',
            'adjustment_method': 'qfq', 'source': 'longbridge', 'source_adjustment': 'ForwardAdjust',
            'source_endpoint': 'fixture', 'prices_csv': prices.name,
            'prices_sha256': hashlib.sha256(prices.read_bytes()).hexdigest(),
            'calendar_csv': calendar.name, 'calendar_start': '2024-11-30',
            'calendar_end': str(target), 'source_window_start': '2024-12-02',
        })
    manifest = {
        'pipeline_version': '1.0', 'as_of': str(target), 'completed_through': str(target),
        'calendar': {'version': 'fixture', 'authority': 'synthetic',
                     'csv_sha256': hashlib.sha256(calendar.read_bytes()).hexdigest()},
        'instruments': instruments,
    }
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps(manifest))
    records, output = load_hpr(path, target, {'510300'}, require_store=True)
    assert set(records) == {'510300'}
    assert records['510300']['hpr'] == 4
    assert records['510300']['data_quality_status'] == 'FULL'
    assert output['summary']['total'] == 1
    assert load_hpr(path, target, {'513290'}, require_store=True) == ({}, None)
    (tmp_path / instruments[0]['prices_csv']).write_text('corrupt')
    with pytest.raises(ValueError, match='SHA-256 mismatch'):
        load_hpr(path, target, {'510300'}, require_store=True)
