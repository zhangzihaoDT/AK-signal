import hashlib
import json
from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from scripts.exploration.etf_volume_watch import (
    CORE_INDEX_BY_CODE,
    CORE_INDEX_HIGHLIGHTS,
    FAF_SNAPSHOT,
    ROOT,
    TABLE_COLUMNS,
    add_ma_deviations,
    audit_price_basis,
    build_price_basis_diff,
    calculate_adjusted_metrics,
    render_hpr_sparkline,
    render_audit_html,
    render_dashboard_html,
)
from src.research.etf_watchlist_hpr import (
    add_hpr_columns,
    calculate_hpr_history,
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
        '代码', 'ETF简称', '现价', '单日涨幅', '偏离MA30', '偏离MA50',
        '偏离MA200', '2年赔率', '分类子类', 'ashare-cycle',
    )


def test_ashare_cycle_core_index_highlights_are_explicit_and_unique():
    by_name = {item['name']: item['codes'] for item in CORE_INDEX_HIGHLIGHTS}
    assert list(by_name) == [
        '沪深300', '中证500', '中证1000', '科创50', '双创50', '创业板指',
        '中证A500', '中证2000', '中证全指', '红利低波',
    ]
    assert len(CORE_INDEX_BY_CODE) == 45
    assert by_name['创业板指'] == (
        '159915', '159952', '159977', '159971', '159205', '159247', '159957',
    )
    assert not {'159949', '159682', '159681'} & set(by_name['创业板指'])
    assert by_name['红利低波'] == ('512890', '563020', '159547')
    assert '159680' in by_name['中证1000']
    assert '512500' in by_name['中证500']
    assert '159552' in by_name['中证2000']
    assert '588380' in by_name['双创50']
    assert CORE_INDEX_BY_CODE['588000']['name'] == '科创50'
    assert CORE_INDEX_BY_CODE['159781']['name'] == '双创50'
    assert CORE_INDEX_BY_CODE['512890']['name'] == '红利低波'
    assert by_name['中证全指'] == ()


def test_missing_hpr_stays_unavailable_without_fallback():
    result = add_hpr_columns(pd.DataFrame({'代码': ['510300']}), {})

    assert pd.isna(result.loc[0, '2年赔率'])
    assert result.loc[0, '赔率状态'] == 'UNAVAILABLE'
    assert result.loc[0, '赔率数据质量'] == 'UNAVAILABLE'
    assert '缺少复权 ETF 行情 manifest' in result.loc[0, '赔率说明']


def test_hpr_sparkline_breaks_at_missing_values_and_exposes_tooltip():
    html = render_hpr_sparkline([
        {'date': '2026-12-01', 'hpr': 1.2, 'data_quality_status': 'FULL'},
        {'date': '2026-12-02', 'hpr': None, 'data_quality_status': 'UNAVAILABLE'},
        {'date': '2026-12-03', 'hpr': 0.8, 'data_quality_status': 'FULL'},
    ])

    assert '<svg' in html
    assert '<polyline' not in html
    assert '2026-12-02：不可计算' in html


def test_hpr_history_recalculates_each_date_with_the_same_engine(tmp_path, monkeypatch):
    sessions = pd.bdate_range('2024-11-29', '2026-11-30')
    dates = [session.date().isoformat() for session in sessions]
    closes = [100 + (index % 37) * 0.31 + (index % 9) * 0.07 for index in range(len(dates))]
    calendar = tmp_path / 'calendar.csv'
    calendar.write_text('trade_date\n' + '\n'.join(dates) + '\n', encoding='utf-8')
    prices = tmp_path / 'prices.csv'
    pd.DataFrame({
        'trade_date': dates,
        'close': closes,
        'series_price_basis': 'adjusted_etf_close',
        'adjustment_method': 'qfq',
    }).to_csv(prices, index=False)
    target = date.fromisoformat(dates[-1])
    manifest_path = tmp_path / 'manifest.json'
    legacy_manifest = {
        'as_of': str(target),
        'completed_through': str(target),
        'lookback_years': 2,
        'instruments': [{
            'symbol': '510300', 'series_mode': 'etf',
            'price_basis': 'adjusted_etf_close', 'adjustment_method': 'qfq',
            'source': 'test_fixture', 'prices_csv': prices.name,
            'calendar_csv': calendar.name, 'calendar_start': dates[0],
            'calendar_end': dates[-1], 'listing_date': dates[0],
            'listing_date_verified': True, 'source_window_start': dates[0],
        }],
    }
    manifest_path.write_text(json.dumps(legacy_manifest), encoding='utf-8')
    current_records, _ = load_hpr(manifest_path, target, {'510300'})
    adjusted_manifest = {
        'completed_through': str(target), 'lookback_years': 2,
        'manifest_sha256': 'fixture-hash',
        'calendar': {'csv': calendar.name, 'start': dates[0], 'end': dates[-1]},
        'instruments': [{
            'symbol': '510300', 'source': 'test_fixture',
            'source_endpoint': 'fixture', 'prices_csv': prices.name,
            'listing_date': dates[0], 'listing_date_verified': True,
            'source_window_start': dates[0],
        }],
    }
    monkeypatch.setattr(
        'src.research.etf_watchlist_hpr.read_watchlist_adjusted_batch',
        lambda *_args, **_kwargs: (adjusted_manifest, {}),
    )
    trend_dates = dates[-7:]

    trend = calculate_hpr_history(
        manifest_path, target, {'510300'}, trend_dates, current_records,
    )

    observations = trend['results'][0]['observations']
    assert trend['observation_dates'] == trend_dates
    assert len(observations) == 7
    assert observations[-1]['hpr'] == current_records['510300']['hpr']
    assert len({row['hpr'] for row in observations}) > 1


def test_dashboard_separates_user_summary_from_engineering_audit():
    result = pd.DataFrame({
        '现价': [1.0], '偏离MA200': [0.02], '赔率状态': ['OK'],
        '赔率数据质量': ['FULL'], 'MA30': [0.9], 'MA50': [0.9],
        'MA200': [0.9], 'MA250': [0.9], '复权现价校验': ['MATCH'],
        '价格质量状态': ['ACCEPTED'],
    })
    manifest = {'instruments': [{'source': 'approved/adjusted.parquet'}]}
    audit = {
        'version': 'FAF V1.3',
        'status_counts': {'classified': 1},
        'proposed_category_counts': {'cash_flow': 1},
        'rule_conflict_count': 0,
        'inputs_sha256': {str(FAF_SNAPSHOT.relative_to(ROOT)): 'snapshot-hash'},
    }

    dashboard = render_dashboard_html(
        date(2026, 12, 3), result, '<button>类别</button>', '<section>表格</section>',
        '', audit_url='audit.html',
    )
    audit_page = render_audit_html(
        date(2026, 12, 3), result, manifest, audit, data_url='.',
        candidate_url='asset/manifest.json', dashboard_url='etf_volume_watch.html',
        hpr_output={
            'engine_version': '9.9',
            'lookback_years': 3,
            'summary': {'calculable': 1, 'data_quality_counts': {'FULL': 1}},
        },
    )

    assert '可排名 1/1' in dashboard
    assert '数据口径与工程审计' in dashboard
    assert '单日涨幅' in dashboard
    assert '点击表头可按任意列升降序排序' in dashboard
    assert 'sort-button' in dashboard
    assert 'core-legend' in dashboard
    assert '双创50' in dashboard
    assert '单日涨幅' in audit_page
    assert 'approved/adjusted.parquet' not in dashboard
    assert '质量状态' not in dashboard
    assert '数据来源' not in dashboard
    assert 'approved/adjusted.parquet' in audit_page
    assert 'role="progressbar"' in audit_page
    assert '均线偏离率' in audit_page
    assert '完整两年历史' in audit_page
    assert '3 年赔率 HPR V9.9' in audit_page
    assert '2026-11-30 快照' in audit_page
    assert 'FAF V1.3 候选分类' in audit_page
    assert 'price_basis_audit.json' in audit_page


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


def _adjusted_asset(code, dates, closes, quality='ACCEPTED', actions=None):
    return {
        'quality_status': quality,
        'source': 'tencent_raw_day+aksignal_affine_engine',
        'source_endpoint': 'newfqkline_get',
        'price_basis': 'adjusted_etf_close',
        'anchor_date': dates[-1],
        'corporate_action_status': 'CONFIRMED_ACTION' if actions else 'CONFIRMED_NO_ACTION',
        'corporate_actions': actions or [],
        'source_window_start': dates[0],
        'prices': tuple({
            'trade_date': date.fromisoformat(day),
            'close': close,
        } for day, close in zip(dates, closes)),
    }


def test_dashboard_uses_adjusted_history_and_raw_anchor_for_all_ma_windows():
    sessions = pd.bdate_range(end='2026-11-27', periods=250)
    session_strings = [day.date().isoformat() for day in sessions]
    closes = [Decimal('5.000')] * 249 + [Decimal('10.000')]
    target = date.fromisoformat(session_strings[-1])
    cohort = pd.DataFrame([{'fund_code': '510300', 'fund_name': '沪深300ETF'}])
    bars = pd.DataFrame([{
        'date': pd.Timestamp(target), 'close': 10.0, 'fund_code': '510300',
        'price_provider': 'sina', 'price_endpoint': 'fund_etf_hist_sina',
        'series_price_basis': 'unadjusted',
    }])
    asset = _adjusted_asset(
        '510300', session_strings, closes,
        actions=[{'effective_date': '2026-01-01', 'kind': 'split', 'amount': '2'}],
    )

    result = calculate_adjusted_metrics(
        cohort, bars, session_strings, target, {'510300': asset}
    )

    assert result.loc[0, '现价'] == 10.0
    assert result.loc[0, '单日涨幅'] == pytest.approx(1.0)
    assert result.loc[0, 'MA1'] == 10.0
    assert result.loc[0, 'MA30'] == pytest.approx((29 * 5 + 10) / 30)
    assert result.loc[0, 'MA50'] == pytest.approx((49 * 5 + 10) / 50)
    assert result.loc[0, 'MA200'] == pytest.approx((199 * 5 + 10) / 200)
    assert result.loc[0, 'MA250'] == pytest.approx((249 * 5 + 10) / 250)
    assert result.loc[0, '偏离MA200'] == pytest.approx(10 / ((199 * 5 + 10) / 200) - 1)
    assert result.loc[0, '复权现价校验'] == 'MATCH'
    assert result.loc[0, '公司行为数'] == 1
    assert result.loc[0, '历史价格口径'] == 'adjusted_etf_close'


def test_dashboard_rejects_raw_anchor_mismatch_and_missing_adjusted_history():
    target = date(2026, 11, 27)
    sessions = pd.bdate_range(end=target, periods=250)
    session_strings = [day.date().isoformat() for day in sessions]
    asset = _adjusted_asset(
        '510300', session_strings, [Decimal('1.000')] * 250
    )
    cohort = pd.DataFrame([{'fund_code': '510300', 'fund_name': '沪深300ETF'}])
    bars = pd.DataFrame([{
        'date': pd.Timestamp(target), 'close': 1.001, 'fund_code': '510300',
        'price_provider': 'sina', 'price_endpoint': 'fund_etf_hist_sina',
        'series_price_basis': 'unadjusted',
    }])
    with pytest.raises(ValueError, match='不一致'):
        calculate_adjusted_metrics(cohort, bars, session_strings, target, {'510300': asset})
    with pytest.raises(ValueError, match='自主复权资产缺失'):
        calculate_adjusted_metrics(cohort, bars, session_strings, target, {})


def test_dashboard_preserves_short_listing_ma200_unavailable():
    target = date(2026, 11, 27)
    sessions = pd.bdate_range(end=target, periods=250)
    session_strings = [day.date().isoformat() for day in sessions]
    short_dates = session_strings[-150:]
    closes = [Decimal('1.000')] * 149 + [Decimal('1.100')]
    cohort = pd.DataFrame([{'fund_code': '159247', 'fund_name': '短历史ETF'}])
    bars = pd.DataFrame([{
        'date': pd.Timestamp(target), 'close': 1.1, 'fund_code': '159247',
        'price_provider': 'sina', 'price_endpoint': 'fund_etf_hist_sina',
        'series_price_basis': 'unadjusted',
    }])
    asset = _adjusted_asset(
        '159247', short_dates, closes, quality='LISTING_LIMITED'
    )

    result = calculate_adjusted_metrics(
        cohort, bars, session_strings, target, {'159247': asset}
    )

    assert pd.notna(result.loc[0, 'MA30'])
    assert pd.notna(result.loc[0, 'MA50'])
    assert pd.isna(result.loc[0, 'MA200'])
    assert pd.isna(result.loc[0, 'MA250'])
    assert result.loc[0, '状态'] == '200日窗口缺价'
    assert result.loc[0, '价格质量状态'] == 'LISTING_LIMITED'


def test_price_basis_diff_audit_covers_44_event_etfs_and_588290():
    codes = [f'{500001 + index:06d}' for index in range(258)]
    codes[20] = '588290'
    event_codes = set(codes[13:57])
    event_codes.add('588290')
    adjusted_rows = []
    old_rows = []
    assets = {}
    for index, code in enumerate(codes):
        limited = index < 10
        current = 1.0
        ma30, ma50 = 1.0, 1.0
        ma200 = None if limited else 1.0
        ma250 = None if index < 13 else 1.0
        dev30 = dev50 = 0.0
        dev200 = None if limited else 0.0
        dev250 = None if index < 13 else 0.0
        candidate_metrics = {
            'current_close': '1.0',
            'ma30': str(ma30),
            'ma50': str(ma50),
            'ma200': str(ma200) if ma200 is not None else None,
            'ma250': str(ma250) if ma250 is not None else None,
            'deviation_ma30': str(dev30),
            'deviation_ma50': str(dev50),
            'deviation_ma200': str(dev200) if dev200 is not None else None,
            'deviation_ma250': str(dev250) if dev250 is not None else None,
        }
        actions = ([{'kind': 'split', 'effective_date': '2026-08-24'}]
                   if code in event_codes else [])
        assets[code] = {
            'quality_status': 'LISTING_LIMITED' if limited else 'ACCEPTED',
            'candidate_metrics': candidate_metrics,
            'corporate_actions': actions,
            'prices': [{'close': Decimal('1.0')}],
        }
        adjusted_rows.append({
            '代码': code, 'ETF简称': code, '现价': current,
            'MA30': ma30, 'MA50': ma50, 'MA200': ma200, 'MA250': ma250,
            '偏离MA30': dev30, '偏离MA50': dev50,
            '偏离MA200': dev200, '偏离MA250': dev250,
            '复权现价校验': 'MATCH', '价格质量状态': assets[code]['quality_status'],
            '公司行为证据状态': 'CONFIRMED_ACTION' if actions else 'CONFIRMED_NO_ACTION',
            '公司行为数': len(actions), '目标交易日': '2026-11-27',
            '复权基准日': '2026-11-27', '状态': '200日窗口缺价' if limited else '完整',
        })
        old_rows.append({
            '代码': code, 'ETF简称': code, '现价': current,
            'MA30': ma30, 'MA50': ma50,
            'MA200': None if limited else (2.0 if code in event_codes else 1.0),
            '偏离MA200': None if limited else (
                current / (2.0 if code in event_codes else 1.0) - 1
            ),
            '状态': '200日窗口缺价' if limited else '完整',
        })
    adjusted = pd.DataFrame(adjusted_rows)
    old = pd.DataFrame(old_rows)
    diff = build_price_basis_diff(old, adjusted, assets)

    report = audit_price_basis(old, adjusted, diff, assets)

    assert report['status'] == 'PASS'
    assert report['ma200_changed_total'] == 44
    assert report['ma200_changed_without_corporate_action'] == 0
    assert report['ma200_unavailable_listing_limited'] == 10
    assert report['588290']['old_ma200'] == 2.0
    assert report['588290']['new_ma200'] == 1.0
