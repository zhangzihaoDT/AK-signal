"""Refresh the fixed 2026-11-20 million-lot ETF cohort and render its dashboard."""
import argparse
from datetime import date, datetime
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from decimal import Decimal
import json
import os
import re
import runpy

import numpy as np
import pandas as pd

from src.common.batch_release import atomic_json, fingerprint
from src.etf_signal.data_source import fetch_etf_hist_sina_batch
from src.market_facts.calendar import SessionCalendar
from src.market_facts.etf_adjusted import (
    read_adjusted_manifest,
    read_watchlist_adjusted_batch,
    watchlist_adjusted_manifest_path,
)

ROOT = Path(__file__).resolve().parents[2]
COHORT = ROOT / 'config/etf_volume_1m_lots_20261120.csv'
STORE = ROOT / 'data/audits/etf_volume_watch'
WINDOWS = (1, 30, 50, 200, 250)
FAF = ROOT / '.agents/skills/etf-faf-classifier'
NAME_REFERENCE = ROOT / 'config/etf_classification_facts.json'
FAF_SNAPSHOT = ROOT / 'data/reference/etf_faf/v1.3-candidate/20261130/metadata_snapshot.csv'
FAF_EVIDENCE = FAF / 'references/reviewed-products.v1.2.csv'
FAF_AUDIT_REVIEW = ROOT / 'config/etf_faf_volume_watch_audit_20261130.csv'
HPR_ENGINE = ROOT / '.agents/skills/historical-payoff-ratio/scripts/calculate.py'
TABS = ('cash_flow', 'technology', 'multi_strategy', 'interest_rate_hedge', 'commodities')
FAF_FILES = ('etf_faf_classification.csv', 'etf_faf_review.csv', 'etf_faf_audit.json')
HPR_CALCULABLE = {'OK', 'AT_HIGH', 'AT_LOW'}
TABLE_COLUMNS = (
    '代码', 'ETF简称', '现价', '偏离MA30', '偏离MA50', '偏离MA200',
    '2年赔率', '分类子类',
)
METRIC_TOLERANCE = 1e-10


def render_faf(cohort, result, stage, formats):
    classifier = runpy.run_path(str(FAF / 'scripts/classify.py'), init_globals={'RULE_VERSION': '1.3'})
    exchange = cohort.exchange.map({'SSE': 'SH', 'SZSE': 'SZ'})
    if exchange.isna().any():
        raise ValueError('FAF 样本含无法识别的交易所')
    records = json.loads(NAME_REFERENCE.read_text(encoding='utf-8'))['records']
    names = {record['fund_code']: record['fund_name'] for record in records}
    inputs = cohort.assign(
        symbol=cohort.fund_code + '.' + exchange,
        exchange=exchange,
        etf_name=cohort.fund_name,
    ).merge(pd.read_csv(FAF_SNAPSHOT, dtype=str, keep_default_na=False).drop(columns='exchange'),
            on='symbol', how='left', validate='one_to_one')
    reviewed = pd.read_csv(FAF_EVIDENCE, dtype=str, keep_default_na=False).set_index('symbol')
    evidence_fields = [field for field in classifier['METADATA'] if field in reviewed]
    evidence = reviewed[evidence_fields].replace('', pd.NA).reindex(inputs.symbol)
    evidence.index = inputs.index
    inputs[evidence_fields] = evidence.combine_first(inputs[evidence_fields])
    inputs['name_cn'] = inputs.name_cn.replace('', pd.NA).fillna(inputs.fund_code.map(names))
    inputs['metadata_source'] = inputs.metadata_source.replace('', pd.NA).fillna(
        inputs.fund_code.map(lambda code: f'config/{NAME_REFERENCE.name}#{code}'
                             if code in names else f'config/{COHORT.name}#{code}')
    )
    inputs['metadata_status'] = inputs.metadata_status.replace('', pd.NA).fillna('name_only')
    review = pd.read_csv(FAF_AUDIT_REVIEW, dtype=str, keep_default_na=False).set_index('symbol')
    if not review.index.is_unique or not review.index.isin(inputs.symbol).all():
        raise ValueError('FAF 验收清单包含重复或样本之外的证券')
    inputs = inputs.join(review.drop(columns='metadata_source').add_prefix('review_'), on='symbol')
    accepted = review.loc[review.audit_disposition.eq('evidence_supported')]
    supported = inputs.symbol.isin(accepted.index)
    for target, source in [('benchmark_index', 'audit_benchmark'), ('metadata_source', 'metadata_source'),
                           ('evidence_date', 'audit_date')]:
        inputs.loc[supported, target] = inputs.loc[supported, 'symbol'].map(accepted[source])
    inputs.loc[supported, ['product_type', 'asset_class', 'investment_strategy', 'metadata_status']] = (
        'ETF', '股票', '被动跟踪', 'verified'
    )
    input_path = stage / 'etf_faf_input.csv'
    inputs.to_csv(input_path, index=False, encoding='utf-8-sig')
    audit = classifier['run'](input_path, stage)
    audit['inputs_sha256'] = {
        str(path.relative_to(ROOT)): fingerprint(path) for path in
        (COHORT, NAME_REFERENCE, FAF_SNAPSHOT, FAF_EVIDENCE, FAF_AUDIT_REVIEW,
         classifier['RULES'], classifier['ALIASES'])
    }
    atomic_json(stage / FAF_FILES[2], audit)
    mapping = pd.read_csv(stage / FAF_FILES[0], dtype=str, keep_default_na=False)
    mapping = mapping.set_index('fund_code')
    view = result.join(
        mapping[['functional_category', 'functional_subcategory', 'proposed_category',
                 'proposed_subcategory', 'classification_status', 'reason_code']], on='代码', validate='one_to_one',
    )
    view['FAF 状态'] = view.classification_status.map({
        'pending_review': '待核验', 'unclassified': '未归类', 'out_of_scope': '非样本范围',
        'classified': '已核验',
    })
    view.loc[view.reason_code.eq('rule_conflict'), 'FAF 状态'] = '规则冲突 · 待核验'
    view['分类子类'] = view.functional_subcategory.replace('', pd.NA).fillna(
        view.proposed_subcategory.replace('', '—')
    )
    category_for_display = view.functional_category.replace('', pd.NA).fillna(view.proposed_category)
    def table(category):
        group = view.loc[
            category_for_display.eq(category),
            list(TABLE_COLUMNS),
        ]
        html = group.to_html(index=False, na_rep='—', formatters=formats, border=0)
        if len(group):
            html = compact_table_html(html)
        return len(group), html if len(group) else '<p class="empty">该类别暂无候选 ETF。</p>'

    tabs = []
    panels = []
    for index, category in enumerate(TABS):
        count, html = table(category)
        label = classifier['CATS'][category]
        selected = 'true' if index == 0 else 'false'
        visibility = '' if index == 0 else ' hidden'
        tabs.append(
            f'<button type="button" role="tab" id="tab-{category}" aria-controls="panel-{category}" '
            f'aria-selected="{selected}" tabindex="{0 if index == 0 else -1}">{label} <span>{count}</span></button>'
        )
        panels.append(
            f'<section role="tabpanel" id="panel-{category}" aria-labelledby="tab-{category}" '
            f'tabindex="0"{visibility}>{html}</section>'
        )
    details = []
    for category, label in [('broad_market', '宽基'), ('sector', '行业'), ('', '无候选分类')]:
        count, html = table(category)
        details.append(f'<details><summary>{label} <span>{count}</span></summary>'
                       f'<section aria-label="{label}" tabindex="0">{html}</section></details>')
    return ''.join(tabs), ''.join(panels), ''.join(details), audit


def compact_table_html(html):
    """Keep generated table markup stable and compact without changing its UI."""
    opening = re.search(r'<table\b[^>]*>', html)
    header = re.search(r'<thead>.*?</thead>', html, re.DOTALL)
    body = re.search(r'<tbody>(.*?)</tbody>', html, re.DOTALL)
    if not opening or not header or not body:
        raise ValueError('FAF table HTML structure changed')
    compact = lambda value: re.sub(r'\s*\n\s*', '', value).strip()
    rows = [compact(row) for row in re.findall(
        r'<tr\b.*?</tr>', body.group(1), re.DOTALL
    )]
    joined_rows = '\n    '.join(rows)
    return (
        f'{opening.group(0)}\n  {compact(header.group(0))}\n'
        f'  <tbody>\n    {joined_rows}\n  </tbody>\n</table>'
    )


def load_hpr(manifest_path, target, symbols, *, require_store=False):
    """Run HPR on the dated store; explicit legacy research manifests remain supported."""
    if manifest_path is None:
        return {}, None

    manifest_path = Path(manifest_path).resolve()
    if not manifest_path.is_file():
        return {}, None
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if manifest.get('dataset') == 'etf_watchlist_adjusted_price':
        manifest, _ = read_watchlist_adjusted_batch(manifest_path, target, symbols)
        candidate_manifest = {
            'as_of': target.isoformat(),
            'completed_through': target.isoformat(),
            'lookback_years': 2,
            'instruments': [{
                'symbol': item['symbol'],
                'series_mode': 'etf',
                'price_basis': 'adjusted_etf_close',
                'adjustment_method': 'qfq',
                'source': item['source'],
                'source_endpoint': item['source_endpoint'],
                'prices_csv': item['prices_csv'],
                'calendar_csv': manifest['calendar']['csv'],
                'calendar_start': manifest['calendar']['start'],
                'calendar_end': target.isoformat(),
                'listing_date': item['listing_date'],
                'listing_date_verified': item['listing_date_verified'],
                'source_window_start': item['source_window_start'],
                'point_in_time_verified': False,
            } for item in manifest['instruments']],
        }
        engine = runpy.run_path(str(HPR_ENGINE))
        output = engine['scan'](
            candidate_manifest,
            base_dir=manifest_path.parent,
            as_of=target.isoformat(),
            lookback_years=2,
        )
        return validate_hpr_output(output, target, symbols), output
    if require_store or 'pipeline_version' in manifest:
        manifest = read_adjusted_manifest(manifest_path, target, symbols)
        if not manifest['instruments']:
            return {}, None
    if manifest.get('lookback_years', 2) != 2:
        raise ValueError('赔率 manifest 必须使用 2 年观察窗口')
    engine = runpy.run_path(str(HPR_ENGINE))
    output = engine['scan'](
        manifest,
        base_dir=manifest_path.parent,
        as_of=target.isoformat(),
        lookback_years=2,
    )
    if output['requested_as_of'] != target.isoformat() or output['lookback_years'] != 2:
        raise ValueError('赔率计算目标日或观察窗口不匹配')

    return validate_hpr_output(output, target, symbols), output


def validate_hpr_output(output, target, symbols):
    if output['requested_as_of'] != target.isoformat() or output['lookback_years'] != 2:
        raise ValueError('赔率计算目标日或观察窗口不匹配')
    records = {}
    for record in output['results']:
        symbol = record['symbol']
        if symbol not in symbols:
            raise ValueError(f'赔率 manifest 含观察样本之外的证券: {symbol}')
        if symbol in records:
            raise ValueError(f'赔率 manifest 含重复证券: {symbol}')
        if record['series_mode'] != 'etf':
            raise ValueError(f'{symbol} 看板赔率必须使用 ETF 自身行情')
        if record['price_basis'] != 'adjusted_etf_close':
            raise ValueError(f'{symbol} 赔率价格口径无效')
        if record['calculation_status'] in HPR_CALCULABLE:
            if record['as_of'] != target.isoformat():
                raise ValueError(f'{symbol} 赔率目标行情日不匹配')
            if record['calculation_status'] in {'OK', 'AT_HIGH'} and record['hpr'] is None:
                raise ValueError(f'{symbol} 可计算赔率缺少数值')
        records[symbol] = record
    return records


def add_hpr_columns(result, records):
    """Keep all ETFs; absent manifest/data never falls back to unadjusted bars."""
    hpr_values = []
    calc_statuses = []
    quality_statuses = []
    explanations = []
    for code in result['代码']:
        record = records.get(code)
        if record is None:
            hpr_values.append(np.nan)
            calc_statuses.append('UNAVAILABLE')
            quality_statuses.append('UNAVAILABLE')
            explanations.append('缺少复权 ETF 行情 manifest 或该证券价格序列')
            continue
        valid = record['calculation_status'] in HPR_CALCULABLE
        hpr_values.append(record['hpr'] if valid else np.nan)
        calc_statuses.append(record['calculation_status'])
        quality_statuses.append(record['data_quality_status'])
        explanations.append('；'.join(record.get('warnings', [])))
    result['2年赔率'] = hpr_values
    result['赔率状态'] = calc_statuses
    result['赔率数据质量'] = quality_statuses
    result['赔率说明'] = explanations
    return result


def add_ma_deviations(result):
    """Add current-close deviations from each displayed moving average."""
    for window in WINDOWS[1:]:
        if f'MA{window}' not in result:
            continue
        average = result[f'MA{window}']
        deviation = result['现价'].div(average) - 1
        result[f'偏离MA{window}'] = deviation.where(
            result['现价'].notna() & average.notna() & average.gt(0)
        )
    return result


def calculate_adjusted_metrics(cohort, bars, sessions, target, series_by_code):
    """Use the accepted adjusted store for history and raw Sina close for spot."""
    required = {
        'date', 'close', 'fund_code', 'price_provider', 'price_endpoint',
        'series_price_basis',
    }
    if not required.issubset(bars.columns):
        raise ValueError(f'不复权现价输入缺少字段: {sorted(required - set(bars.columns))}')
    if not bars['fund_code'].astype(str).str.fullmatch(r'\d{6}').all():
        raise ValueError('不复权现价证券代码无效')
    if not bars['price_provider'].eq('sina').all():
        raise ValueError('现价来源不是新浪未复权行情')
    if not bars['price_endpoint'].eq('fund_etf_hist_sina').all():
        raise ValueError('现价接口来源不符合预期')
    if not bars['series_price_basis'].eq('unadjusted').all():
        raise ValueError('现价输入必须声明为未复权收盘')

    target_rows = bars.loc[pd.to_datetime(bars['date']).dt.date.eq(target)].copy()
    if target_rows['fund_code'].duplicated().any():
        raise ValueError('未复权目标日现价存在重复代码')
    target_rows['fund_code'] = target_rows['fund_code'].astype(str)
    spot = target_rows.set_index('fund_code')['close'].to_dict()
    expected_codes = set(cohort['fund_code'].astype(str))
    if set(spot) != expected_codes:
        missing = sorted(expected_codes - set(spot))
        extra = sorted(set(spot) - expected_codes)
        raise ValueError(f'目标日未复权现价覆盖不匹配 missing={missing} extra={extra}')

    sessions = [str(day) for day in sessions if str(day) <= target.isoformat()]
    if not sessions or sessions[-1] != target.isoformat():
        raise ValueError('交易日历缺少目标日')
    rows = []
    for item in cohort.itertuples(index=False):
        code = str(item.fund_code)
        if code not in series_by_code:
            raise ValueError(f'{code}: 自主复权资产缺失；拒绝使用未复权历史替代')
        asset = series_by_code[code]
        prices = {row['trade_date'].isoformat(): row['close']
                  for row in asset['prices']}
        if target.isoformat() not in prices:
            raise ValueError(f'{code}: 自主复权目标日收盘缺失')
        raw_current = Decimal(str(spot[code]))
        adjusted_anchor = prices[target.isoformat()]
        if not raw_current.is_finite() or raw_current <= 0:
            raise ValueError(f'{code}: 不复权目标日现价无效')
        if raw_current != adjusted_anchor:
            raise ValueError(
                f'{code}: 不复权现价与自主复权基准日价格不一致 '
                f'{raw_current} != {adjusted_anchor}'
            )

        row = {
            '代码': code,
            'ETF简称': item.fund_name,
            '现价': float(raw_current),
            '数据来源': asset['source'],
            '历史行情接口': asset['source_endpoint'],
            '历史价格口径': asset['price_basis'],
            '现价来源': 'sina:fund_etf_hist_sina',
            '现价价格口径': 'unadjusted_close',
            '目标交易日': target.isoformat(),
            '复权基准日': asset['anchor_date'],
            '价格质量状态': asset['quality_status'],
            '公司行为证据状态': asset['corporate_action_status'],
            '公司行为数': len(asset['corporate_actions']),
            '复权现价校验': 'MATCH',
            '复权现价校验差': 0.0,
            '自主复权历史起始日': asset['source_window_start'],
            'MA窗口缺失': '',
        }
        missing_windows = []
        for window in WINDOWS:
            if window == 1:
                row['MA1'] = float(raw_current)
                continue
            expected = sessions[-window:]
            available = [prices.get(day) for day in expected]
            if len(expected) != window or any(value is None for value in available):
                row[f'MA{window}'] = np.nan
                missing_windows.append(window)
                continue
            row[f'MA{window}'] = float(
                sum(available, Decimal(0)) / Decimal(window)
            )
        row['MA窗口缺失'] = ','.join(str(window) for window in missing_windows)
        row['状态'] = '完整' if pd.notna(row['MA200']) else '200日窗口缺价'
        rows.append(row)

    result = pd.DataFrame(rows)
    add_ma_deviations(result)
    return result


def build_price_basis_diff(old, new, asset_by_code):
    """Produce a row-level legacy-unadjusted vs candidate-qfq audit."""
    old = old.copy()
    new = new.copy()
    old['代码'] = old['代码'].astype(str).str.zfill(6)
    new['代码'] = new['代码'].astype(str).str.zfill(6)
    if old['代码'].duplicated().any() or new['代码'].duplicated().any():
        raise ValueError('新旧指标审计包含重复代码')
    if set(old['代码']) != set(new['代码']):
        raise ValueError('新旧指标审计样本集合不一致')
    left = old.set_index('代码')
    right = new.set_index('代码')
    records = []
    for code in sorted(right.index):
        current = right.loc[code]
        previous = left.loc[code]
        asset = asset_by_code[code]
        record = {
            '代码': code,
            'ETF简称': current['ETF简称'],
            'price_basis_before': 'unadjusted_close',
            'price_basis_after': 'adjusted_etf_close',
            'target_date': current['目标交易日'],
            'anchor_date': current['复权基准日'],
            'quality_status': current['价格质量状态'],
            'corporate_action_status': current['公司行为证据状态'],
            'corporate_action_count': current['公司行为数'],
            'has_applicable_corporate_action': bool(asset['corporate_actions']),
            'raw_current_close': current['现价'],
            'adjusted_anchor_close': asset['prices'][-1]['close'],
            'current_close_matches_anchor': current['复权现价校验'],
            'old_window_status': previous.get('状态', ''),
            'new_window_status': current['状态'],
        }
        for column in ('现价', *[f'MA{window}' for window in WINDOWS],
                       *[f'偏离MA{window}' for window in WINDOWS[1:]]):
            old_value = previous.get(column, np.nan)
            new_value = current.get(column, np.nan)
            record[f'old_{column}'] = old_value
            record[f'new_{column}'] = new_value
            if pd.notna(old_value) and pd.notna(new_value):
                record[f'delta_{column}'] = float(new_value) - float(old_value)
            else:
                record[f'delta_{column}'] = np.nan
        record['MA200_changed'] = bool(
            pd.notna(record['delta_MA200'])
            and abs(record['delta_MA200']) > METRIC_TOLERANCE
        )
        records.append(record)
    return pd.DataFrame(records)


def audit_price_basis(old, adjusted, diff, asset_by_code):
    """Enforce the P3.3-A regression gates for the full fixed cohort."""
    if len(adjusted) != 258 or adjusted['代码'].nunique() != 258:
        raise ValueError('复权观察池结果必须包含 258 只唯一 ETF')
    if not adjusted['复权现价校验'].eq('MATCH').all():
        raise ValueError('存在现价与复权锚点不匹配的 ETF')
    if len(diff) != 258 or diff['代码'].nunique() != 258:
        raise ValueError('新旧指标差异审计必须覆盖 258 只 ETF')

    candidate_alignment = {}
    adjusted_by_code = adjusted.set_index('代码')
    for window in (30, 50, 200, 250):
        aligned = 0
        for code, row in adjusted_by_code.iterrows():
            candidate_value = asset_by_code[code]['candidate_metrics'].get(f'ma{window}')
            observed = row[f'MA{window}']
            if candidate_value is None:
                if pd.notna(observed):
                    raise ValueError(f'{code}: MA{window} should remain unavailable')
            elif pd.isna(observed) or abs(float(candidate_value) - float(observed)) > METRIC_TOLERANCE:
                raise ValueError(f'{code}: dashboard MA{window} differs from accepted candidate')
            else:
                aligned += 1
        candidate_alignment[f'MA{window}'] = aligned
    for window in (30, 50, 200, 250):
        aligned = 0
        for code, row in adjusted_by_code.iterrows():
            candidate_value = asset_by_code[code]['candidate_metrics'].get(
                f'deviation_ma{window}'
            )
            observed = row[f'偏离MA{window}']
            if candidate_value is None:
                if pd.notna(observed):
                    raise ValueError(f'{code}: MA{window} deviation should remain unavailable')
            elif pd.isna(observed) or abs(float(candidate_value) - float(observed)) > METRIC_TOLERANCE:
                raise ValueError(f'{code}: MA{window} deviation differs from candidate')
            else:
                aligned += 1
        candidate_alignment[f'偏离MA{window}'] = aligned

    missing_200 = set(adjusted.loc[adjusted['MA200'].isna(), '代码'])
    listing_limited = {
        code for code, asset in asset_by_code.items()
        if asset['quality_status'] == 'LISTING_LIMITED'
    }
    if missing_200 != listing_limited or len(missing_200) != 10:
        raise ValueError(
            f'MA200 不可用集合不符合上市历史门槛: '
            f'missing={sorted(missing_200)} listing={sorted(listing_limited)}'
        )

    changed = diff.loc[diff['MA200_changed']]
    changed_with_action = changed['has_applicable_corporate_action'].astype(bool)
    if len(changed) != 44 or not changed_with_action.all():
        raise ValueError('MA200 复权差异回归失败：应为 44 只有公司行为的 ETF')
    no_action_changed = diff.loc[
        ~diff['has_applicable_corporate_action'].astype(bool)
        & diff['MA200_changed']
    ]
    if not no_action_changed.empty:
        raise ValueError('无公司行为 ETF 的 MA200 不应发生超容差变化')

    named = diff.set_index('代码').loc['588290']
    if not named['MA200_changed'] or not named['has_applicable_corporate_action']:
        raise ValueError('588290.SH 份额折算回归未体现 MA200 修正')
    return {
        'status': 'PASS',
        'watchlist_count': len(adjusted),
        'current_close_anchor_matches': int(adjusted['复权现价校验'].eq('MATCH').sum()),
        'ma200_available': int(adjusted['MA200'].notna().sum()),
        'ma200_unavailable_listing_limited': len(missing_200),
        'ma200_changed_total': len(changed),
        'ma200_changed_with_corporate_action': int(changed_with_action.sum()),
        'ma200_changed_without_corporate_action': len(no_action_changed),
        '588290': {
            'old_ma200': float(named['old_MA200']),
            'new_ma200': float(named['new_MA200']),
            'delta': float(named['delta_MA200']),
            'corporate_action_count': int(named['corporate_action_count']),
        },
        'ma30_changed': int((diff['delta_MA30'].abs() > METRIC_TOLERANCE).sum()),
        'ma50_changed': int((diff['delta_MA50'].abs() > METRIC_TOLERANCE).sum()),
        'ma200_changed': int(changed['MA200_changed'].sum()),
        'ma250_available': int(adjusted['MA250'].notna().sum()),
        'candidate_indicator_alignment': candidate_alignment,
    }



def render_dashboard_html(target, result, tabs, panels, details, *, audit_url):
    current = int(result['现价'].count())
    ranked = int(result['偏离MA200'].count())
    total = len(result)
    return f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>百万手 ETF 均线观察 · {target}</title>
<style>
:root{{font-family:system-ui,sans-serif;color:#1f2d3d;background:#fff9ef}}
main{{max-width:1100px;margin:3rem auto;padding:0 1rem}} h1{{margin-bottom:.4rem;color:#06213d}}
p{{color:#6b7c8f;line-height:1.6}} section{{overflow:auto;background:white;border:1px solid #ddeff8;border-radius:.7rem}}
table{{width:100%;border-collapse:collapse;white-space:nowrap;font-variant-numeric:tabular-nums}}
th,td{{padding:.65rem .85rem;text-align:right;border-bottom:1px solid #edf1f5}}
th{{background:#174a7c;color:white}} td:nth-child(-n+2),th:nth-child(-n+2){{text-align:left}}
tr:hover td{{background:#edf5fc}} a{{color:#174a7c}}
[role=tablist]{{display:flex;gap:.4rem;overflow:auto;margin:1.2rem 0 .6rem;padding:4px}}
[role=tab]{{font:inherit;font-weight:600;white-space:nowrap;cursor:pointer;color:#174a7c;
  border:1px solid #bdcfe0;background:white;border-radius:.4rem;padding:.55rem .8rem}}
[role=tab][aria-selected=true]{{background:#ddeff8;border-color:#3281b3;box-shadow:inset 0 -3px #d79a36}}
:focus-visible{{outline:2px solid #174a7c;outline-offset:2px}}
[role=tab] span{{font-variant-numeric:tabular-nums;color:#6b7c8f;margin-left:.35em}}
.audit-link{{display:inline-block;margin:.15rem 0 1rem;font-weight:650}}
</style>
<main><h1>百万手 ETF 均线观察</h1>
<p>{target} 收盘 · 固定样本 {total} 只 · 收盘 {current}/{total} · 可排名 {ranked}/{total}</p>
<p>按相对 MA200 偏离率排序；偏离率用于观察价格位置，2 年赔率仅描述自身历史区间，不代表上涨概率或交易建议。</p>
<a class="audit-link" href="{audit_url}">数据口径与工程审计 →</a>
<div role="tablist" aria-label="FAF 功能类别">{tabs}</div>
{panels}
{details}
</main>
<script>
const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
function selectTab(active) {{
  for (const tab of tabs) {{
    const selected = tab === active;
    tab.setAttribute('aria-selected', String(selected));
    tab.tabIndex = selected ? 0 : -1;
    document.getElementById(tab.getAttribute('aria-controls')).hidden = !selected;
  }}
}}
tabs.forEach((tab, index) => {{
  tab.addEventListener('click', () => selectTab(tab));
  tab.addEventListener('keydown', (event) => {{
    const destination = {{
      ArrowRight: (index + 1) % tabs.length,
      ArrowLeft: (index + tabs.length - 1) % tabs.length,
      Home: 0,
      End: tabs.length - 1
    }}[event.key];
    if (destination === undefined) return;
    event.preventDefault();
    selectTab(tabs[destination]);
    tabs[destination].focus();
  }});
}});
</script></html>
"""


def render_audit_html(target, result, adjusted_manifest, audit, *, data_url, candidate_url,
                      dashboard_url, hpr_output):
    current = int(result['现价'].count())
    total = len(result)
    hpr_summary = (hpr_output or {}).get('summary', {})
    hpr_count = int(hpr_summary.get(
        'calculable', result['赔率状态'].isin(HPR_CALCULABLE).sum()
    ))
    hpr_years = (hpr_output or {}).get('lookback_years', 2)
    hpr_version = (hpr_output or {}).get('engine_version', '1.4.1')
    verified_count = audit['status_counts']['classified']
    candidate_count = audit['status_counts'].get(
        'pending_review',
        sum(audit['proposed_category_counts'].values()) - verified_count,
    )
    hpr_quality_counts = hpr_summary.get(
        'data_quality_counts', result['赔率数据质量'].value_counts().to_dict()
    )
    ma_counts = {
        f'MA{window}': int(result[f'MA{window}'].notna().sum())
        for window in (30, 50, 200, 250)
    }
    anchor_matches = int(result['复权现价校验'].eq('MATCH').sum())
    price_quality_counts = result['价格质量状态'].value_counts().to_dict()
    pct = lambda count, denominator=total: 100 * count / denominator if denominator else 0
    cohort = pd.read_csv(COHORT, dtype={'fund_code': str}, usecols=['date', 'volume_lots'])
    cohort_dates = cohort['date'].dropna().astype(str).unique()
    cohort_match = re.search(r'_(\d+(?:\.\d+)?)m_lots_(\d{8})$', COHORT.stem)
    if len(cohort_dates) != 1 or not cohort_match:
        raise ValueError('固定 ETF 样本的日期或成交量门槛元数据不明确')
    cohort_date = pd.Timestamp(cohort_dates[0]).strftime('%Y-%m-%d')
    filename_date = datetime.strptime(cohort_match.group(2), '%Y%m%d').strftime('%Y-%m-%d')
    if cohort_date != filename_date:
        raise ValueError('固定 ETF 样本日期与清单文件名不一致')
    volume_threshold = int(Decimal(cohort_match.group(1)) * 1_000_000)
    cohort_description = (
        f'固定样本基准日 {cohort_date} · 成交量至少 {volume_threshold:,} 手'
    )
    snapshot_inputs = [
        source for source in audit.get('inputs_sha256', {})
        if Path(source).name == 'metadata_snapshot.csv'
    ]
    snapshot_date = '分类审计回执所列快照'
    if len(snapshot_inputs) == 1:
        snapshot_stamp = Path(snapshot_inputs[0]).parent.name
        try:
            snapshot_date = datetime.strptime(snapshot_stamp, '%Y%m%d').strftime('%Y-%m-%d')
        except ValueError:
            pass
    faf_version = audit.get('version', 'FAF 候选版')

    def progress(count, label):
        return (
            f'<div class="progress" role="progressbar" aria-label="{escape(label)}" '
            f'aria-valuemin="0" aria-valuemax="{total}" aria-valuenow="{count}">'
            f'<span style="width:{pct(count):.2f}%"></span></div>'
        )

    ma_labels = {
        30: 'MA30', 50: 'MA50', 200: 'MA200', 250: 'MA250',
    }
    ma_cards = ''.join(
        f'<article class="window-card"><div class="window-title"><strong>{ma_labels[window]}</strong>'
        f'<span>{ma_counts[f"MA{window}"]}/{total}</span></div>'
        f'{progress(ma_counts[f"MA{window}"], f"MA{window} 覆盖率")}'
        f'<small>{pct(ma_counts[f"MA{window}"]):.1f}% 覆盖</small></article>'
        for window in (30, 50, 200, 250)
    )
    quality_labels = {
        'ACCEPTED': '价格质量已验收',
        'LISTING_LIMITED': '上市历史受限',
        'ACCEPTED_OFFICIAL_SUSPENSION': '官方停牌证据已验收',
    }
    quality_items = ''.join(
        f'<li><span>{escape(quality_labels.get(status, status))}</span>'
        f'<strong>{count} 只</strong></li>'
        for status, count in sorted(price_quality_counts.items())
    )
    hpr_labels = {
        'FULL': ('完整两年历史', 'full'),
        'PARTIAL': ('上市不足两年', 'partial'),
        'GAPPED': ('历史行情存在缺口', 'gapped'),
        'TRUNCATED': ('历史采集截断', 'other'),
        'UNVERIFIED': ('质量未核验', 'other'),
        'UNAVAILABLE': ('不可用', 'other'),
        'INVALID_DATA': ('数据无效', 'other'),
    }
    hpr_segments = ''.join(
        f'<span class="segment {hpr_labels.get(status, (status, "other"))[1]}" '
        f'title="{escape(hpr_labels.get(status, (status, "other"))[0])}：{count} 只" '
        f'style="width:{pct(count):.2f}%"></span>'
        for status, count in hpr_quality_counts.items() if count
    )
    hpr_items = ''.join(
        f'<article class="hpr-card"><span class="dot {hpr_labels.get(status, (status, "other"))[1]}"></span>'
        f'<div><strong>{escape(hpr_labels.get(status, (status, "other"))[0])}</strong>'
        f'<small>{count} 只 · {pct(count):.1f}%</small></div></article>'
        for status, count in sorted(hpr_quality_counts.items()) if count
    )
    hpr_summary = '；'.join(
        f'{hpr_labels.get(status, (status, "other"))[0]} {count} 只'
        for status, count in sorted(hpr_quality_counts.items())
    )
    history_source = escape(adjusted_manifest['instruments'][0]['source'])
    class_pct = pct(verified_count)
    class_candidate_pct = pct(candidate_count)
    hpr_link = (
        f'<a href="{data_url}/hpr.json">2年赔率计算结果</a> ·'
        if hpr_output is not None else ''
    )
    return f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>百万手 ETF 均线观察 · 数据口径与审计 · {target}</title>
<style>
:root{{font-family:system-ui,sans-serif;color:#1f2d3d;background:#fff9ef}}
main{{max-width:1000px;margin:3rem auto;padding:0 1rem}} h1{{margin-bottom:.4rem;color:#06213d}}
h2{{margin:0 0 .5rem;color:#174a7c;font-size:1.15rem}}
p,li{{color:#6b7c8f;line-height:1.7}} a{{color:#174a7c}}
.lead{{margin:0 0 1.4rem}}
.card{{margin:1rem 0;padding:1.2rem;background:white;border:1px solid #ddeff8;border-radius:.8rem;box-shadow:0 4px 14px #06213d0a}}
.card p:last-child{{margin-bottom:0}}
.summary-grid{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:.8rem;margin:1rem 0}}
.summary,.window-card,.hpr-card{{background:#f8fbfd;border:1px solid #e4edf3;border-radius:.65rem;padding:.9rem}}
.summary span,.summary small,.window-card small,.hpr-card small{{display:block;color:#6b7c8f}}
.summary strong{{display:block;color:#06213d;font-size:1.65rem;font-variant-numeric:tabular-nums;margin:.25rem 0}}
.window-grid{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:.7rem;margin:1rem 0}}
.window-title{{display:flex;justify-content:space-between;gap:.5rem;margin-bottom:.6rem;font-variant-numeric:tabular-nums}}
.progress,.segmented{{height:9px;overflow:hidden;border-radius:99px;background:#e8eef2}}
.progress span{{display:block;height:100%;border-radius:inherit;background:#257ab0}}
.window-card small{{margin-top:.45rem}}
.quality-list{{display:flex;flex-wrap:wrap;gap:.5rem;padding:0;list-style:none}}
.quality-list li{{display:flex;gap:.45rem;align-items:center;padding:.3rem .6rem;border-radius:99px;background:#f1f6f9;font-size:.88rem}}
.quality-list strong{{color:#174a7c}}
.segmented{{display:flex;height:14px;margin:1rem 0 .7rem}}
.segment{{height:100%;min-width:2px}}
.full{{background:#257ab0}} .partial{{background:#d79a36}} .gapped{{background:#a54514}} .other{{background:#aab7c2}}
.hpr-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:.6rem}}
.hpr-card{{display:flex;align-items:center;gap:.65rem}}
.hpr-card strong{{display:block;color:#1f2d3d}} .hpr-card small{{margin-top:.2rem}}
.dot{{flex:0 0 10px;width:10px;height:10px;border-radius:50%}}
.class-header{{display:flex;align-items:baseline;justify-content:space-between;gap:1rem;flex-wrap:wrap}}
.class-header strong{{font-size:1.7rem;color:#06213d;font-variant-numeric:tabular-nums}}
.class-track{{display:flex;height:12px;overflow:hidden;border-radius:99px;background:#e8eef2;margin:.8rem 0}}
.class-verified{{background:#257ab0;width:{class_pct:.2f}%}}
.class-pending{{background:#d79a36;width:{class_candidate_pct:.2f}%}}
.legend{{display:flex;gap:1rem;flex-wrap:wrap;color:#6b7c8f;font-size:.9rem}}
.legend i{{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:.35rem}}
.sources{{font-size:.9rem;overflow-wrap:anywhere}}
.links{{line-height:2}}
.table-wrap{{overflow-x:auto}}
table{{width:100%;border-collapse:collapse;min-width:560px}}
th,td{{padding:.7rem .75rem;text-align:left;vertical-align:top;border-bottom:1px solid #e8eef2;line-height:1.55}}
thead th{{color:#174a7c;background:#f1f7fa}}
tbody th{{width:30%;color:#1f2d3d;font-weight:650}}
@media(max-width:650px){{main{{margin:1.5rem auto}}.summary-grid{{grid-template-columns:1fr}}.window-grid{{grid-template-columns:repeat(2,minmax(0,1fr))}}}}
</style>
<main><a href="{dashboard_url}">← 返回看板</a>
<h1>数据口径与工程审计</h1>
<p class="lead">{target} 收盘 · {total} 只固定样本 · 最新行情覆盖 {current}/{total} · 复权价格锚点一致 {anchor_matches}/{total}<br>{cohort_description}</p>
<section class="card">
<h2>行情数据是否可靠？</h2>
<div class="summary-grid">
  <article class="summary"><span>最新行情覆盖率</span><strong>{pct(current):.1f}%</strong><small>{current} / {total} 只</small></article>
  <article class="summary"><span>复权价格锚点一致率</span><strong>{pct(anchor_matches):.1f}%</strong><small>{anchor_matches} / {total} 只 · {target}</small></article>
</div>
<p>历史价格使用 AKsignal 自主前复权收盘，最新价格使用新浪未复权收盘；逐只核对最新交易日与复权基准日收盘一致。历史均线与 HPR 使用同一目标日自主复权候选，现价不回退到未复权历史行情。</p>
<h3>均线窗口覆盖</h3>
<div class="window-grid">{ma_cards}</div>
<p>长期均线需对应交易日窗口价格齐全。缺失主要来自上市历史不足或窗口覆盖限制；覆盖状态仅说明数据完整度，不代表交易信号。</p>
<ul class="quality-list">{quality_items}</ul>
<p class="sources">历史资产：<code>{history_source}</code> · adjusted_etf_close/qfq<br>
最新行情：新浪 fund_etf_hist_sina · unadjusted_close</p>
</section>
<section class="card">
<h2>指标是如何计算的？</h2>
<div class="table-wrap"><table>
<thead><tr><th>指标</th><th>计算口径</th></tr></thead>
<tbody>
<tr><th>现价、MA1</th><td>最新交易日收盘价（新浪未复权收盘）</td></tr>
<tr><th>MA30/50/200/250</th><td>对应交易日窗口的前复权平均收盘价，要求窗口价格齐全</td></tr>
<tr><th>均线偏离率</th><td>当前价格 ÷ 对应均线 − 1</td></tr>
<tr><th>{hpr_years} 年赔率 HPR V{escape(str(hpr_version))}</th><td>（历史窗口最高收盘 − 当前收盘）÷（当前收盘 − 历史窗口最低收盘）</td></tr>
</tbody></table></div>
<p>历史均线与 HPR 使用同一目标日自主前复权资产；现价仍取新浪未复权收盘，并与该日复权基准价格逐只核对一致。这样不混用未复权历史序列，减少分红、折算等公司行为对历史比较的影响。</p>
</section>
<section class="card">
<h2>{hpr_years} 年赔率的数据完整性如何？</h2>
<div class="class-header"><span>2 年赔率可计算</span><strong>{hpr_count}/{total}</strong></div>
<p>可计算不等于全部拥有完整两年历史。历史不足两年的标的按可用区间计算，实际窗口与质量状态保留在明细及 HPR 回执中；HPR 描述历史区间，不代表上涨概率或交易建议。</p>
<div class="segmented" role="img" aria-label="历史质量构成：{escape(hpr_summary)}">{hpr_segments}</div>
<div class="hpr-grid">{hpr_items}</div>
</section>
<section class="card">
<h2>ETF 资产分类完成了吗？</h2>
<div class="class-header"><span>{escape(faf_version)} 候选分类核验进度</span><strong>{class_pct:.1f}%</strong></div>
<div class="class-track" role="img" aria-label="已核验 {verified_count} 只，待核验 {candidate_count} 只">
  <span class="class-verified"></span><span class="class-pending"></span>
</div>
<div class="legend"><span><i style="background:#257ab0"></i>已核验：{verified_count} 只</span>
<span><i style="background:#d79a36"></i>待核验：{candidate_count} 只</span></div>
<p>分类仍处于候选阶段，证据来自 {escape(snapshot_date)} 快照；未核验候选不视为已证实分类。分类状态不影响均线与赔率指标的独立计算。</p>
</section>
<section class="card">
<h2>复核材料</h2>
<p class="links"><a href="{data_url}/metrics.csv">行情明细</a> · {hpr_link}
<a href="{data_url}/metrics_price_basis_diff.csv">新旧价格口径差异</a> ·
<a href="{data_url}/price_basis_audit.json">复权口径验收</a> ·
<a href="{candidate_url}">自主复权候选 Manifest</a> ·
<a href="{data_url}/etf_faf_classification.csv">分类 CSV</a> ·
<a href="{data_url}/etf_faf_review.csv">复核清单</a> ·
<a href="{data_url}/etf_faf_audit.json">分类审计</a></p>
</section>
</main>
</html>
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date', required=True, type=date.fromisoformat)
    parser.add_argument('--offline', action='store_true', help='Render the saved snapshot')
    parser.add_argument(
        '--adjusted-manifest', '--hpr-manifest', dest='adjusted_manifest', type=Path,
        help='目标日 P3.3-A 观察池自主复权候选 Manifest；缺失或覆盖不全时拒绝生成看板',
    )
    args = parser.parse_args()
    target = args.date
    calendar = SessionCalendar.load(ROOT / 'config/market_calendars/XSHG.json')
    if target not in calendar.days or datetime.now().astimezone() < datetime.fromisoformat(calendar.closes[str(target)]):
        parser.error('需要已收盘的有效沪深交易日')
    calendar_sessions = [day for day in calendar.days if day <= target]
    sessions = pd.DatetimeIndex(calendar_sessions[-250:])
    if len(sessions) < 250:
        parser.error('交易日历不足 250 个交易日')
    cohort = pd.read_csv(COHORT, dtype={'fund_code': str})
    if len(cohort) != 258 or not cohort.fund_code.is_unique:
        parser.error('固定清单应为 258 个唯一基金代码')
    symbols = set(cohort.fund_code)
    adjusted_manifest_path = (args.adjusted_manifest or watchlist_adjusted_manifest_path(ROOT, target)).resolve()
    if not adjusted_manifest_path.is_file():
        parser.error(
            f'目标日缺少已验收观察池自主复权资产，拒绝使用未复权历史行情: '
            f'{adjusted_manifest_path}'
        )
    adjusted_manifest, adjusted_series = read_watchlist_adjusted_batch(
        adjusted_manifest_path, target, symbols
    )
    if {item['symbol'] for item in adjusted_manifest['instruments']} != symbols:
        parser.error('自主复权资产必须恰好覆盖固定 258 只 ETF')

    batch = STORE / target.strftime('%Y%m%d')
    batch.mkdir(parents=True, exist_ok=True)
    snapshot = batch / 'sina_daily.parquet'
    baseline_path = batch / 'metrics_unadjusted_baseline.csv'
    with TemporaryDirectory(dir=batch) as temp:
        stage = Path(temp)
        if args.offline:
            if not snapshot.is_file():
                parser.error(f'离线行情快照不存在: {snapshot}')
            bars = pd.read_parquet(snapshot)
        else:
            request = [(code, sessions[0].strftime('%Y%m%d'), target.strftime('%Y%m%d'))
                       for code in cohort.fund_code]
            frames = fetch_etf_hist_sina_batch(request, workers=1)
            if not frames:
                raise RuntimeError('新浪未返回任何数据，保留现有报告')
            bars = pd.concat([frame.assign(fund_code=code) for code, frame in frames.items()],
                             ignore_index=True)
            bars.to_parquet(stage / snapshot.name, index=False)
        if not baseline_path.exists():
            old_metrics = batch / 'metrics.csv'
            old_manifest_path = batch / 'manifest.json'
            if not old_metrics.is_file() or not old_manifest_path.is_file():
                parser.error('缺少可复核的旧版观察池指标，拒绝更新看板')
            old_manifest = json.loads(old_manifest_path.read_text(encoding='utf-8'))
            if old_manifest.get('price_basis') != 'unadjusted_close_only':
                parser.error('旧指标不是已声明的未复权基线，拒绝生成差异审计')
            baseline_path.write_bytes(old_metrics.read_bytes())
        old_metrics_frame = pd.read_csv(baseline_path, dtype={'代码': str})
        if len(old_metrics_frame) != 258 or old_metrics_frame['代码'].nunique() != 258:
            parser.error('旧指标基线不含 258 只唯一 ETF')

        result = calculate_adjusted_metrics(
            cohort, bars, calendar_sessions, target, adjusted_series
        )
        hpr_records, hpr_output = load_hpr(
            adjusted_manifest_path, target, symbols, require_store=True,
        )
        add_hpr_columns(result, hpr_records)
        result['HPR来源'] = 'P3.3-A 自主前复权行情 · HPR V1.4.1'
        result['HPR价格口径'] = 'adjusted_etf_close'
        result = result.sort_values(['偏离MA200', '代码'], ascending=[False, True])
        current = int(result['现价'].count())
        ranked = int(result['偏离MA200'].count())
        hpr_count = int(result['赔率状态'].isin(HPR_CALCULABLE).sum())
        asset_by_code = adjusted_series
        basis_diff = build_price_basis_diff(
            old_metrics_frame, result, asset_by_code
        )
        regression = audit_price_basis(
            old_metrics_frame, result, basis_diff, asset_by_code
        )
        old_metrics_sha256 = fingerprint(baseline_path)
        candidate_manifest_sha256 = adjusted_manifest['manifest_sha256']
        result.to_csv(stage / 'metrics.csv', index=False, encoding='utf-8-sig')
        basis_diff.to_csv(
            stage / 'metrics_price_basis_diff.csv', index=False, encoding='utf-8-sig'
        )
        price_basis_audit = {
            'version': '1.0',
            'status': regression['status'],
            'trade_date': target.isoformat(),
            'adjustment_anchor_date': target.isoformat(),
            'historical_price_basis': 'adjusted_etf_close',
            'current_price_basis': 'unadjusted_close',
            'current_source': 'sina:fund_etf_hist_sina',
            'adjusted_manifest': str(adjusted_manifest_path.relative_to(ROOT)),
            'adjusted_manifest_sha256': candidate_manifest_sha256,
            'old_metrics_source': str(baseline_path.relative_to(ROOT)),
            'old_metrics_sha256': old_metrics_sha256,
            'new_metrics_sha256': fingerprint(stage / 'metrics.csv'),
            'difference_csv': 'metrics_price_basis_diff.csv',
            'difference_csv_sha256': fingerprint(stage / 'metrics_price_basis_diff.csv'),
            'regression': regression,
            'metric_formula_changes': False,
            'hpr_formula_changes': False,
            'fallback_to_unadjusted_history': False,
        }
        atomic_json(stage / 'price_basis_audit.json', price_basis_audit)
        formats = {name: '{:.4f}'.format for name in ['现价', *(f'MA{n}' for n in WINDOWS)]}
        for window in WINDOWS:
            formats[f'偏离MA{window}'] = '{:+.2%}'.format
        formats['2年赔率'] = '{:.2f}'.format
        tabs, panels, details, audit = render_faf(cohort, result, stage, formats)
        data_url = f'../data/audits/etf_volume_watch/{target:%Y%m%d}'
        report = render_dashboard_html(
            target, result, tabs, panels, details,
            audit_url=f'{data_url}/audit.html',
        )
        audit_report = render_audit_html(
            target, result, adjusted_manifest, audit,
            data_url='.',
            candidate_url=os.path.relpath(adjusted_manifest_path, start=batch),
            dashboard_url='../../../../dashboards/etf_volume_watch.html',
            hpr_output=hpr_output,
        )
        (stage / 'audit.html').write_text(audit_report, encoding='utf-8')
        if not args.offline:
            os.replace(stage / snapshot.name, snapshot)
        if not baseline_path.exists():
            raise RuntimeError('旧版未复权基线在验收过程中消失，停止替换看板')
        for filename in (
            'metrics.csv', 'metrics_price_basis_diff.csv', 'price_basis_audit.json',
            'etf_faf_input.csv', 'audit.html', *FAF_FILES,
        ):
            os.replace(stage / filename, batch / filename)
        if hpr_output is not None:
            atomic_json(stage / 'hpr.json', hpr_output)
            os.replace(stage / 'hpr.json', batch / 'hpr.json')
        atomic_json(batch / 'manifest.json', {
            'trade_date': str(target),
            'provider': 'sina+aksignal_adjusted_candidate',
            'current_price_basis': 'unadjusted_close',
            'historical_price_basis': 'adjusted_etf_close',
            'adjustment_method': 'qfq',
            'adjustment_anchor_date': str(target),
            'adjusted_manifest_path': str(adjusted_manifest_path.relative_to(ROOT)),
            'adjusted_manifest_sha256': candidate_manifest_sha256,
            'cohort_sha256': fingerprint(COHORT), 'snapshot_sha256': fingerprint(snapshot),
            'calendar_sha256': fingerprint(ROOT / 'config/market_calendars/XSHG.json'),
            'count': len(result), 'current_count': current, 'ranked_count': ranked,
            'legacy_unadjusted_metrics_sha256': old_metrics_sha256,
            'adjusted_metrics_sha256': fingerprint(batch / 'metrics.csv'),
            'price_basis_diff_sha256': fingerprint(batch / 'metrics_price_basis_diff.csv'),
            'price_basis_audit_sha256': fingerprint(batch / 'price_basis_audit.json'),
            'current_close_anchor_match_count': regression['current_close_anchor_matches'],
            'quality_status_counts': result['价格质量状态'].value_counts().to_dict(),
            'hpr_manifest_sha256': candidate_manifest_sha256,
            'hpr_calculable_count': hpr_count,
            'hpr_full_coverage_count': int(result['赔率数据质量'].eq('FULL').sum()),
            'metric_formula_changes': False,
            'hpr_formula_changes': False,
            'fallback_to_unadjusted_history': False,
        })
        destination = ROOT / 'dashboards/etf_volume_watch.html'
        (stage / destination.name).write_text(report, encoding='utf-8')
        os.replace(stage / destination.name, destination)
    print(f'{target} rows={len(result)} current={current} ranked={ranked} {destination}')


if __name__ == '__main__':
    main()
