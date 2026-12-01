"""Refresh the fixed 2026-11-20 million-lot ETF cohort and render its dashboard."""
import argparse
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import runpy

import numpy as np
import pandas as pd

from src.common.batch_release import atomic_json, fingerprint
from src.etf_signal.data_source import fetch_etf_hist_sina_batch
from src.market_facts.calendar import SessionCalendar
from src.market_facts.etf_adjusted import adjusted_manifest_path, read_adjusted_manifest

ROOT = Path(__file__).resolve().parents[2]
COHORT = ROOT / 'config/etf_volume_1m_lots_20261120.csv'
STORE = ROOT / 'data/audits/etf_volume_watch'
WINDOWS = (1, 30, 50, 200)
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


def load_hpr(manifest_path, target, symbols, *, require_store=False):
    """Run HPR on the dated store; explicit legacy research manifests remain supported."""
    if manifest_path is None:
        return {}, None

    manifest_path = Path(manifest_path).resolve()
    if not manifest_path.is_file():
        return {}, None
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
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
    return records, output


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
        average = result[f'MA{window}']
        deviation = result['现价'].div(average) - 1
        result[f'偏离MA{window}'] = deviation.where(
            result['现价'].notna() & average.notna() & average.gt(0)
        )
    return result



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date', required=True, type=date.fromisoformat)
    parser.add_argument('--offline', action='store_true', help='Render the saved snapshot')
    parser.add_argument(
        '--hpr-manifest', type=Path,
        help='2年复权 ETF 行情 manifest；默认读取目标日公共复权行情资产',
    )
    args = parser.parse_args()
    target = args.date
    calendar = SessionCalendar.load(ROOT / 'config/market_calendars/XSHG.json')
    if target not in calendar.days or datetime.now().astimezone() < datetime.fromisoformat(calendar.closes[str(target)]):
        parser.error('需要已收盘的有效沪深交易日')
    sessions = pd.DatetimeIndex([day for day in calendar.days if day <= target][-200:])
    if len(sessions) < 200:
        parser.error('交易日历不足 200 个交易日')
    cohort = pd.read_csv(COHORT, dtype={'fund_code': str})
    if len(cohort) != 258 or not cohort.fund_code.is_unique:
        parser.error('固定清单应为 258 个唯一基金代码')
    batch = STORE / target.strftime('%Y%m%d')
    batch.mkdir(parents=True, exist_ok=True)
    snapshot = batch / 'sina_daily.parquet'
    with TemporaryDirectory(dir=batch) as temp:
        stage = Path(temp)
        if args.offline:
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
        groups = dict(tuple(bars.groupby('fund_code')))
        rows = []
        for item in cohort.itertuples():
            row = {'代码': item.fund_code, 'ETF简称': item.fund_name}
            frame = groups.get(item.fund_code)
            prices = pd.Series(index=sessions, dtype=float)
            status = '目标日行情缺失'
            if frame is not None and not frame.date.duplicated().any():
                prices = frame.set_index('date').close.reindex(sessions)
                prices = prices.where(np.isfinite(prices) & prices.gt(0))
            elif frame is not None:
                status = '行情日期重复'
            row['现价'] = prices.iloc[-1]
            for window in WINDOWS:
                values = prices.tail(window)
                row[f'MA{window}'] = values.mean() if values.notna().all() else np.nan
            if pd.notna(row['现价']):
                status = '完整' if pd.notna(row['MA200']) else '200日窗口缺价'
            row['状态'] = status
            rows.append(row)
        result = pd.DataFrame(rows)
        add_ma_deviations(result)
        hpr_manifest_path = args.hpr_manifest
        if hpr_manifest_path is None:
            default_hpr_manifest = adjusted_manifest_path(ROOT, target)
            if default_hpr_manifest.exists():
                hpr_manifest_path = default_hpr_manifest
        if hpr_manifest_path is not None and not hpr_manifest_path.is_file():
            print(f'warning: HPR manifest not found; mark HPR unavailable: {hpr_manifest_path}')
            hpr_manifest_path = None
        hpr_records, hpr_output = load_hpr(
            hpr_manifest_path, target, set(result['代码']),
            require_store=args.hpr_manifest is None,
        )
        add_hpr_columns(result, hpr_records)
        result = result.sort_values(['偏离MA200', '代码'], ascending=[False, True])
        current = int(result['现价'].count())
        ranked = int(result['偏离MA200'].count())
        hpr_count = int(result['赔率状态'].isin(HPR_CALCULABLE).sum())
        if not current:
            raise RuntimeError('全部目标日行情缺失，保留现有报告')
        result.to_csv(stage / 'metrics.csv', index=False, encoding='utf-8-sig')
        formats = {name: '{:.4f}'.format for name in ['现价', *(f'MA{n}' for n in WINDOWS)]}
        for window in WINDOWS:
            formats[f'偏离MA{window}'] = '{:+.2%}'.format
        formats['2年赔率'] = '{:.2f}'.format
        tabs, panels, details, audit = render_faf(cohort, result, stage, formats)
        data_url = f'../data/audits/etf_volume_watch/{target:%Y%m%d}'
        verified_count = audit['status_counts']['classified']
        candidate_count = sum(audit['proposed_category_counts'].values()) - verified_count
        hpr_quality_counts = result['赔率数据质量'].value_counts().to_dict()
        hpr_full = int(hpr_quality_counts.get('FULL', 0))
        hpr_partial = int(hpr_quality_counts.get('PARTIAL', 0))
        hpr_truncated = int(hpr_quality_counts.get('TRUNCATED', 0))
        hpr_gapped = int(hpr_quality_counts.get('GAPPED', 0))
        hpr_unverified = int(hpr_quality_counts.get('UNVERIFIED', 0))
        hpr_unavailable = int(hpr_quality_counts.get('UNAVAILABLE', 0))
        hpr_invalid = int(hpr_quality_counts.get('INVALID_DATA', 0))
        hpr_link = (
            f'<a href="{data_url}/hpr.json">2年赔率计算结果</a> ·'
            if hpr_output is not None else ''
        )
        report = f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>百万手 ETF 均线观察 · {target}</title>
<style>
:root{{font-family:system-ui,sans-serif;color:#16283e;background:#f2f5f9}}
main{{max-width:1100px;margin:3rem auto;padding:0 1rem}} h1{{margin-bottom:.4rem}}
p{{color:#42566b;line-height:1.6}} section{{overflow:auto;background:white;border:1px solid #dbe4ed;border-radius:.7rem}}
table{{width:100%;border-collapse:collapse;white-space:nowrap;font-variant-numeric:tabular-nums}}
th,td{{padding:.65rem .85rem;text-align:right;border-bottom:1px solid #edf1f5}}
th{{background:#173651;color:white}} td:nth-child(-n+2),th:nth-child(-n+2){{text-align:left}}
tr:hover td{{background:#edf5fc}} a{{color:#135c96}}
[role=tablist]{{display:flex;gap:.4rem;overflow:auto;margin:1.2rem 0 .6rem;padding:4px}}
[role=tab]{{font:inherit;font-weight:600;white-space:nowrap;cursor:pointer;color:#173651;
  border:1px solid #bdcfe0;background:white;border-radius:.4rem;padding:.55rem .8rem}}
[role=tab][aria-selected=true]{{background:#def1fc;border-color:#3281b3;box-shadow:inset 0 -3px #ff7a2f}}
:focus-visible{{outline:2px solid #135c96;outline-offset:2px}}
[role=tab] span,summary span{{font-variant-numeric:tabular-nums;color:#42566b;margin-left:.35em}}
details{{margin-top:.7rem;background:white;border:1px solid #dbe4ed;border-radius:.7rem}}
summary,.empty{{padding:.7rem .9rem}} summary{{cursor:pointer;font-weight:600}}
details section{{border-radius:0;border-width:1px 0 0}}
</style>
<main><h1>百万手 ETF 均线观察</h1>
<p>{target} 收盘 · 258 只固定样本 · 收盘 {current}/258 · 可排名 {ranked}/258</p>
<p>样本为 2026-11-20 成交量至少 100 万手的 ETF。行情取新浪未复权日收盘，MA1 等于当日收盘。各均线要求对应交易日窗口价格齐全，偏离率为收盘价 ÷ MA200 − 1，缺失值排在末尾。</p>
<p>2年赔率按 ETF 自身复权日收盘计算：(窗口最高收盘 − 当前收盘) ÷ (当前收盘 − 窗口最低收盘)。历史不足两年的标的按可用区间计算，并在行情明细及 HPR 回执中保留实际窗口和质量状态；该指标仅描述历史区间位置，不代表上涨概率或交易建议。</p>
<p>2年赔率可计算 {hpr_count}/258（完整 {hpr_full}，上市历史较短 {hpr_partial}，采集截断 {hpr_truncated}，有缺口 {hpr_gapped}，质量未核验 {hpr_unverified}，不可用 {hpr_unavailable}，数据无效 {hpr_invalid}）。缺少目标日复权行情 manifest 时保留不可用状态，不回退至未复权行情。</p>
<p>{audit['version']} 候选版 · 已核验 {verified_count}/{len(result)} · 待核验候选 {candidate_count}/{len(result)} · 规则冲突 {audit['rule_conflict_count']} 只。分类证据使用 2026-11-30 快照。</p>
<p><a href="{data_url}/metrics.csv">行情明细</a> · {hpr_link}
<a href="{data_url}/etf_faf_classification.csv">分类 CSV</a> ·
<a href="{data_url}/etf_faf_review.csv">复核清单</a> ·
<a href="{data_url}/etf_faf_audit.json">分类审计</a></p>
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
        if not args.offline:
            os.replace(stage / snapshot.name, snapshot)
        for filename in ('metrics.csv', 'etf_faf_input.csv', *FAF_FILES):
            os.replace(stage / filename, batch / filename)
        if hpr_output is not None:
            atomic_json(stage / 'hpr.json', hpr_output)
            os.replace(stage / 'hpr.json', batch / 'hpr.json')
        atomic_json(batch / 'manifest.json', {
            'trade_date': str(target), 'provider': 'sina', 'price_basis': 'unadjusted_close_only',
            'cohort_sha256': fingerprint(COHORT), 'snapshot_sha256': fingerprint(snapshot),
            'calendar_sha256': fingerprint(ROOT / 'config/market_calendars/XSHG.json'),
            'count': len(result), 'current_count': current, 'ranked_count': ranked,
            'hpr_manifest_sha256': fingerprint(hpr_manifest_path) if hpr_manifest_path else None,
            'hpr_calculable_count': hpr_count,
            'hpr_full_coverage_count': hpr_full,
        })
        destination = ROOT / 'dashboards/etf_volume_watch.html'
        (stage / destination.name).write_text(report, encoding='utf-8')
        os.replace(stage / destination.name, destination)
    print(f'{target} rows={len(result)} current={current} ranked={ranked} {destination}')


if __name__ == '__main__':
    main()
