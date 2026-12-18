"""Build the offline ashare-cycle page from its audited history snapshot."""
from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
import hashlib
from html import escape
import json
import math
import os
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import pandas as pd
import plotly.graph_objects as go

TOPIC_DIR = Path(__file__).resolve().parent
HTML_FILENAME = "csi500_price_channel.html"
UPPER_2025_DATE = "2025-09-28"
LOWER_2025_DATE = "2025-06-23"
CSI1000_EVENT_DATE = "2022-03-28"
INK = "#243442"
GRAPHITE = "#556270"
GRID = "#E1E8EC"
PRICE = "#233B51"
UPPER = "#257AB0"
LOWER = "#73478F"
MID = "#6D7985"
HPR_LABELS = (("1", "HPR-1Y", "1 年赔率"), ("2", "HPR-2Y", "2 年赔率"))
CARD_ORDER = ("000300", "000905", "000852", "000688", "931643", "399006", "000510", "932000", "000985")

parser = ArgumentParser(description=__doc__)
parser.add_argument("--repo-root", type=Path, default=Path.cwd(), help="AKsignal 数据所在的项目根目录")
parser.add_argument("--output", type=Path, help="指定离线 HTML 的输出路径")
parser.add_argument("--package", action="store_true", help="同时生成含图表和复现材料的 ZIP")
parser.add_argument("--manifest", type=Path, help="指定已验收数据 Manifest（默认本目录 sources.json）")
args = parser.parse_args()
repo_root = args.repo_root.resolve()
manifest_path = (args.manifest or (TOPIC_DIR / "sources.json")).resolve()
manifest_bytes = manifest_path.read_bytes()
manifest = json.loads(manifest_bytes)
scopes = manifest["indices"]


def load_history(code):
    scope = scopes[code]
    source = repo_root / scope["source"]
    if hashlib.sha256(source.read_bytes()).hexdigest() != scope["source_sha256"]:
        raise ValueError(f"{code}: input CSV does not match the scan receipt.")
    raw = pd.read_csv(source, dtype={"trade_date": str, "index_code": str})
    frame = raw.loc[raw["trade_date"].between(scope["start"], scope["end"])]
    dates = frame["trade_date"].tolist()
    close = frame["close"].to_numpy()
    if (
        len(dates) != scope["bars"]
        or dates != sorted(set(dates))
        or (dates[0], dates[-1]) != (scope["start"], scope["end"])
        or not frame["index_code"].eq(code).all()
        or not frame["source"].eq(manifest["provider"]).all()
        or not frame["price_basis"].eq(manifest["price_basis"]).all()
        or not all(math.isfinite(price) and price > 0 for price in close)
    ):
        raise ValueError(f"{code}: data do not match the audited scope.")
    return dates, close


def load_etf_history(scope, index_dates):
    source = repo_root / scope["source"]
    if hashlib.sha256(source.read_bytes()).hexdigest() != scope["source_sha256"]:
        raise ValueError(f'{scope["symbol"]}: ETF history hash mismatch')
    frame = pd.read_parquet(source)
    dates = frame["date"].dt.strftime("%Y-%m-%d").tolist()
    if (
        not dates or len(dates) != scope["bars"] or dates != sorted(set(dates))
        or (dates[0], dates[-1]) != (scope["start"], scope["end"])
        or not set(dates).issubset(index_dates)
        or not frame["fund_code"].eq(scope["symbol"].split(".")[0]).all()
        or not frame["price_provider"].eq(scope["provider"]).all()
        or not frame["price_endpoint"].eq(scope["endpoint"]).all()
        or not frame["series_price_basis"].eq(scope["price_basis"]).all()
        or not all(math.isfinite(price) and price > 0 for price in frame["close"])
    ):
        raise ValueError(f'{scope["symbol"]}: ETF history differs from audited scope')
    prices = dict(zip(dates, frame["close"], strict=True))
    sessions = [d for d in index_dates if dates[0] <= d <= dates[-1]]
    return sessions, [prices.get(d) for d in sessions]


def render_core_indices(document, supplemental, provenance, payoffs, moving_averages):
    heading = '<section class="core-indices" aria-labelledby="core-heading"><h2 id="core-heading">核心宽基观察</h2>'
    if document is None:
        return heading + '<p class="subtitle">本地暂无已发布的核心宽基事实。</p></section>'

    trade_date = document["trade_date"]
    day = f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}"
    trends = {"RISING": "均线上行", "FALLING": "均线下行", "MIXED": "均线交错", "UNKNOWN": "待数据完整"}
    providers = {"longbridge": "长桥 NoAdjust", "csindex": "中证官方", "tencent": "腾讯备份"}
    cards = []
    rows = [row for row in document["rows"] if row["category"] == "broad"]
    dual_innovation = supplemental["row"] if supplemental else {
        "code": "931643", "provider": "csindex", "status": "UNAVAILABLE", "source_trade_date": None,
        "trend_state": "UNKNOWN", "reason": "缺少同日专题行情",
    }
    rows.append({**dual_innovation, "name": "双创50"})
    card_rank = {code: rank for rank, code in enumerate(CARD_ORDER)}
    rows.sort(key=lambda row: card_rank.get(row["code"], len(card_rank)))
    for row in rows:
        available = row["status"] == "AVAILABLE" and row["source_trade_date"] == day
        trend = trends.get(row["trend_state"], trends["UNKNOWN"]) if available else "待数据完整"
        tone = row["trend_state"].lower() if trend in ("均线上行", "均线下行") else "neutral"
        metrics = []
        same_day = row["source_trade_date"] == day
        close = row.get("close") if same_day else None
        averages = moving_averages.get(row["code"], {})
        for window in (1, 20, 40, 120):
            if window == 1:
                value = row.get("return_1d") if same_day else None
            else:
                average = averages.get(f"ma{window}")
                value = close / average - 1 if close is not None and average and average > 0 else None
            formatted = f"{value:+.2%}" if value is not None and math.isfinite(value) else "—"
            metrics.append(f"<div><dt>MA{window}</dt><dd>{formatted}</dd></div>")
        hpr_metrics = []
        for years, label, name in HPR_LABELS:
            result = payoffs.get(row['code'], {}).get(years, {})
            status = result.get('calculation_status')
            quality = result.get('data_quality_status')
            value = '—'
            scale = ''
            detail_hpr = '同日完整窗口行情不可用'
            if quality == 'FULL':
                if status in ('OK', 'AT_HIGH'):
                    value = f'{result["hpr"]:.2f}'
                elif status == 'AT_LOW':
                    value = '∞'
                detail_hpr = (
                    f'{providers.get(result["source"], result["source"])} · '
                    f'{result["effective_window_start"]} 至 {result["effective_window_end"]}'
                    f' · {result["n_observations"]} 个交易日 · {status}'
                )
                if status in ('OK', 'AT_HIGH', 'AT_LOW'):
                    position = 0.0 if status == 'AT_LOW' else 100 / (1 + result['hpr'])
                    low, current, high = (result[key] for key in (
                        'window_low', 'current_close', 'window_high'))
                    detail_hpr += f' · 低 {low:,.2f} · 收盘 {current:,.2f} · 高 {high:,.2f}'
                    scale = (
                        f'<span class="hpr-scale" role="img" aria-label="收盘位于历史区间的 {position:.1f}%">'
                        f'<span class="hpr-marker" style="left:{position:.4f}%"></span></span>'
                    )
            hpr_metrics.append(
                f'<div title="{escape(detail_hpr)}"><dt>{name}（{label}）</dt><dd>{value}{scale}</dd></div>'
            )
        source = escape(providers.get(row["provider"], row["provider"]))
        if row["code"] == "931643":
            source += " · 专题补充"
        detail = source if available else f"{source} · 数据不可用"
        if not available and row.get("reason"):
            detail = f'<span title="{escape(row["reason"])}">{detail}</span>'
        cards.append(
            f'<article class="index-card {tone}"><h3>{escape(row["name"])}</h3>'
            f'<p class="index-meta">{escape(row["code"])} · {detail}</p>'
            f'<p class="index-trend">{trend}</p><dl>{"".join(metrics)}</dl>'
            f'<dl class="index-hpr">{"".join(hpr_metrics)}</dl></article>'
        )
    return (
        heading + f'<p class="subtitle">{escape(provenance)} · {escape(day)} 收盘 · MA1 相对昨收，其余为收盘价相对均线的偏离 · 趋势状态基于 MA20 / MA60</p>'
        f'<p class="subtitle hpr-note">刻度从窗口最低收盘到最高收盘，橙点标记当日收盘。赔率为（窗口最高收盘 − 当日收盘）÷（当日收盘 − 窗口最低收盘）。</p>'
        f'<div class="index-grid">{"".join(cards)}</div></section>'
    )


def closing_trace(dates, close):
    return go.Scatter(
        x=dates, y=close.tolist(), mode="lines", name="收盘价", legendrank=0,
        line=dict(color=PRICE, width=1.15), opacity=0.64,
        hovertemplate="收盘价 %{y:,.2f}<extra></extra>",
    )


def add_rail(chart, dates, close, name, first_anchor, second_anchor):
    first, first_label = first_anchor
    anchor_date, anchor_price, second_label = second_anchor
    color, rank = (UPPER, 1) if name == "上轨" else (LOWER, 3)
    elapsed_days = np.asarray(dates, dtype="datetime64[D]").astype(int)
    anchor_day = int(np.datetime64(anchor_date, "D").astype(int))
    slope = (anchor_price - close[first]) / (anchor_day - elapsed_days[first])
    rail = close[first] + slope * (elapsed_days - elapsed_days[first])
    rail[:first] = np.nan

    before = slice(first, bisect_left(dates, anchor_date))
    after = slice(bisect_right(dates, anchor_date), None)
    for xs, ys, label, dash in (
        ([*dates[before], anchor_date], [*rail[before], anchor_price], name, "solid"),
        ([anchor_date, *dates[after]], [anchor_price, *rail[after]], f"{name}延长段", "dash"),
    ):
        chart.add_scatter(
            x=xs, y=ys, mode="lines",
            name=label, legendgroup=name, legendrank=rank, showlegend=dash == "solid",
            line=dict(color=color, width=2.8, dash=dash),
            hovertemplate=f"{label} %{{y:,.2f}}<extra></extra>",
        )
    chart.add_scatter(
        x=[dates[first], anchor_date, dates[-1]],
        y=[close[first], anchor_price, rail[-1]],
        text=["", "", f"{name} {rail[-1]:,.0f} 点"],
        textposition="top left" if name == "上轨" else "bottom left",
        textfont=dict(color=color, size=13),
        customdata=[first_label, second_label, f"{name}延长线末点"],
        mode="markers+text", name=f"{name}端点", legendgroup=name, showlegend=False,
        marker=dict(color=color, size=8, line=dict(color="white", width=1)),
        hovertemplate="%{customdata} %{y:,.2f}<extra></extra>",
    )
    print(name, [(dates[first], float(close[first])), (anchor_date, anchor_price),
                 (dates[-1], round(float(rail[-1]), 2))])
    return rail


def add_middle_rail(chart, dates, upper, lower):
    middle = (upper + lower) / 2
    chart.add_scatter(
        x=dates, y=[None if np.isnan(value) else float(value) for value in middle],
        mode="lines", name="中轨", legendrank=2, line=dict(color=MID, width=1.45, dash="dot"),
        hovertemplate="中轨 %{y:,.2f}<extra></extra>",
    )


def recent_range(dates, years=1):
    end = pd.Timestamp(dates[-1])
    start = max(pd.Timestamp(dates[0]), end - pd.DateOffset(years=years))
    return [start.strftime("%Y-%m-%d"), dates[-1]]


dates, close = load_history("000905")
index_2010 = [i for i, day in enumerate(dates) if day.startswith("2010-")]
upper_source = bisect_right(dates, UPPER_2025_DATE) - 1
upper_source_date = dates[upper_source]
upper_price = float(close[upper_source])
lower_price = float(close[dates.index(LOWER_2025_DATE)])
upper_label = f"{UPPER_2025_DATE} 锚点（取 {upper_source_date} 收盘）"

chart = go.Figure(closing_trace(dates, close))
upper = add_rail(
    chart, dates, close, "上轨",
    (max(index_2010, key=close.__getitem__), "2010 年最高收盘"),
    (UPPER_2025_DATE, upper_price, upper_label),
)
lower = add_rail(
    chart, dates, close, "下轨",
    (min(index_2010, key=close.__getitem__), "2010 年最低收盘"),
    (LOWER_2025_DATE, lower_price, f"{LOWER_2025_DATE} 收盘"),
)
add_middle_rail(chart, dates, upper, lower)
chart.add_annotation(
    x=LOWER_2025_DATE, y=lower_price,
    text="情绪震荡结束", showarrow=True, ax=-80, ay=43,
    arrowhead=2, arrowsize=0.85, arrowcolor=LOWER, standoff=5,
    bgcolor="#F3EDF7", bordercolor=LOWER, borderpad=5,
    font=dict(color=INK, size=13),
)
chart.add_annotation(
    x=UPPER_2025_DATE, y=upper_price,
    text="9 月美债暴跌；<br>倬迅说 9 月 28 日以来 ETF 净流入 7600 亿",
    align="left", showarrow=True, ax=-158, ay=-55,
    arrowhead=2, arrowsize=0.85, arrowcolor=UPPER, standoff=5,
    bgcolor="#EDF5FA", bordercolor=UPPER, borderpad=5,
    font=dict(color=INK, size=13),
)
common_layout = dict(
    autosize=True, paper_bgcolor="#FFFFFF", plot_bgcolor="#FFFFFF",
    font=dict(family="system-ui, PingFang SC, Microsoft YaHei, sans-serif", color=INK, size=12),
    margin=dict(l=59, r=21, t=49, b=63),
    hovermode="x unified", dragmode=False,
    hoverlabel=dict(bgcolor="white", bordercolor=GRID, font=dict(color=INK, size=13)),
    legend=dict(orientation="h", x=0, y=-0.07, yanchor="top",
                groupclick="togglegroup"),
    xaxis=dict(
        type="date", showgrid=False,
        tickformat="%Y", hoverformat="%Y-%m-%d", spikemode="across", spikesnap="cursor",
        spikecolor=GRAPHITE, spikethickness=1, spikedash="dot",
        rangeselector=dict(
            x=0, y=1.03, bgcolor="#F0F5F8", activecolor="#D5E9F5",
            buttons=[
                dict(count=1, label="近1年", step="year", stepmode="backward"),
                dict(count=3, label="近3年", step="year", stepmode="backward"),
                dict(count=5, label="近5年", step="year", stepmode="backward"),
                dict(label="全历史", step="all"),
            ],
        ),
        tickformatstops=[
            dict(dtickrange=[None, 86400000 * 7], value="%m-%d"),
            dict(dtickrange=[86400000 * 7, "M12"], value="%Y-%m"),
            dict(dtickrange=["M12", None], value="%Y"),
        ],
        rangeslider=dict(visible=False),
    ),
    yaxis=dict(
        type="log", title=dict(text="指数点位（对数）", standoff=8), tickformat=",d",
        gridcolor=GRID, zeroline=False, fixedrange=True,
    ),
)
chart.update_layout(common_layout)
chart.update_xaxes(range=recent_range(dates))

dates_1000, close_1000 = load_history("000852")
chart_1000 = go.Figure(closing_trace(dates_1000, close_1000))
upper_start_1000 = max(
    (i for i, day in enumerate(dates_1000) if day.startswith("2019-")), key=close_1000.__getitem__,
)
upper_start_date_1000 = dates_1000[upper_start_1000]
upper_source_1000 = bisect_right(dates_1000, UPPER_2025_DATE) - 1
upper_source_date_1000 = dates_1000[upper_source_1000]
lower_start_1000 = int(np.argmin(close_1000))
lower_anchor_1000 = min(
    (i for i, day in enumerate(dates_1000) if day.startswith("2025-")), key=close_1000.__getitem__,
)
lower_anchor_date_1000 = dates_1000[lower_anchor_1000]
upper_1000 = add_rail(
    chart_1000, dates_1000, close_1000, "上轨",
    (upper_start_1000, "2019 年最高收盘"),
    (UPPER_2025_DATE, float(close_1000[upper_source_1000]),
     f"{UPPER_2025_DATE} 锚点（取 {upper_source_date_1000} 收盘）"),
)
lower_1000 = add_rail(
    chart_1000, dates_1000, close_1000, "下轨",
    (lower_start_1000, "全区间最低收盘"),
    (lower_anchor_date_1000, float(close_1000[lower_anchor_1000]), "2025 年最低收盘"),
)
add_middle_rail(chart_1000, dates_1000, upper_1000, lower_1000)
chart_1000.add_annotation(
    x=CSI1000_EVENT_DATE, y=float(close_1000[dates_1000.index(CSI1000_EVENT_DATE)]),
    text="上海 YQ 管制", showarrow=True, ax=-65, ay=-45,
    arrowhead=2, arrowsize=0.85, arrowcolor=UPPER, standoff=5,
    bgcolor="#EDF5FA", bordercolor=UPPER, borderpad=5,
    font=dict(color=INK, size=13),
)
chart_1000.update_layout(common_layout)
chart_1000.update_xaxes(range=recent_range(dates_1000))

post_script = """
const chart = document.getElementById("{plot_id}");

function adjustY() {
  const visibleRange = chart._fullLayout.xaxis.range;
  const first = visibleRange[0].slice(0, 10);
  const last = visibleRange[1].slice(0, 10);
  const bounds = {};
  for (const trace of chart.data) {
    if (trace.visible === false || trace.visible === 'legendonly') continue;
    const axis = (trace.yaxis || 'y').replace('y', 'yaxis');
    for (let i = 0; i < trace.x.length; i++) {
      if (trace.x[i] < first || trace.x[i] > last) continue;
      const value = trace.y[i];
      if (!Number.isFinite(value)) continue;
      const limits = bounds[axis] ||= [Infinity, -Infinity];
      limits[0] = Math.min(limits[0], value);
      limits[1] = Math.max(limits[1], value);
    }
  }
  const ranges = {};
  for (const [axis, [low, high]] of Object.entries(bounds)) {
    const layoutAxis = chart._fullLayout[axis] || {};
    if (layoutAxis.type === 'log' && low > 0) {
      const lo = Math.log10(low);
      const hi = Math.log10(high);
      const pad = Math.max((hi - lo) * 0.065, 0.004);
      ranges[axis + '.range'] = [lo - pad, hi + pad];
    } else {
      const pad = Math.max((high - low) * 0.065, Math.abs(low) * 0.002);
      ranges[axis + '.range'] = [low - pad, high + pad];
    }
  }
  if (Object.keys(ranges).length) return Plotly.relayout(chart, ranges);
}

chart.on('plotly_relayout', update => {
  if (Object.keys(update).some(key => key.startsWith('xaxis.range') || key === 'xaxis.autorange')) {
    adjustY();
  }
});
chart.on('plotly_restyle', adjustY);
adjustY();
"""

def render_chart(figure, div_id, filename, include_plotlyjs=False):
    return figure.to_html(
        full_html=False, include_plotlyjs=include_plotlyjs, div_id=div_id,
        default_height="100%", default_width="100%", post_script=post_script,
        config={
            "responsive": True, "displaylogo": False, "scrollZoom": False,
            "doubleClick": False,
            "toImageButtonOptions": {"filename": filename, "scale": 2},
        },
    )


def history_caption(code):
    scope = scopes[code]
    return (
        f'{code} · {scope["start"]} 至 {scope["end"]} · '
        f'中证官方日收盘指数 · {scope["bars"]:,} 个交易日'
    )


def add_current_price(figure, close):
    color = "#A54514"
    figure.add_hline(
        y=float(close), line=dict(color=color, width=1.3, dash="dot"),
        name="最新收盘", showlegend=True, visible="legendonly",
        label=dict(text=f"最新收盘 {close:,.2f}", textposition="end",
                   yanchor="bottom", font=dict(color=color, size=12)),
    )


def index_etf_panel(code, name, heading_id, chart_id, filename):
    index_dates, index_close = load_history(code)
    figure = go.Figure(closing_trace(index_dates, index_close))
    figure.data[0].name = f"{name}（左轴）"
    scope = manifest["etf_overlays"][code]
    dates, close = load_etf_history(scope, index_dates)
    symbol = scope["symbol"]
    color = "#B34B15"
    figure.add_scatter(
        x=dates, y=close, yaxis="y2", mode="lines", name=f"{symbol}（右轴）",
        line=dict(color=color, width=1.25), connectgaps=False,
        hovertemplate=symbol + " %{y:.3f} 元<extra></extra>",
    )
    figure.update_layout(common_layout)
    figure.update_layout(
        margin=dict(r=78),
        yaxis2=dict(type="log", title=dict(text="ETF 价格（元，对数）", font=dict(color=color)),
                    tickfont=dict(color=color), tickformat=".3f", side="right",
                    overlaying="y", showgrid=False, fixedrange=True),
    )
    figure.update_xaxes(range=recent_range(index_dates))
    add_current_price(figure, index_close[-1])
    plot = render_chart(figure, chart_id, filename)
    return f"""
  <h2 id="{heading_id}">{name}历史价格走势</h2>
  <p class="subtitle">{history_caption(code)}</p>
  <section class="panel" aria-labelledby="{heading_id}">
    <div class="chart">{plot}</div>
    <p class="note">{escape(symbol)} · {escape(scope["name"])} · 新浪日收盘价（未复权） · {scope["start"]} 至 {scope["end"]} · 右轴，单位为元。左轴指数点位与右轴 ETF 价格均为对数坐标。</p>
  </section>
"""


add_current_price(chart, close[-1])
add_current_price(chart_1000, close_1000[-1])
plot = render_chart(chart, "csi500-price-chart", "csi500_price_channel", include_plotlyjs=True)
plot_1000 = render_chart(chart_1000, "csi1000-price-chart", "csi1000_price_channel")
star_panel = index_etf_panel("000688", "科创50", "star50-heading", "star50-price-chart", "star50_price_history")
dual_panel = index_etf_panel("931643", "双创50", "dual-innovation-heading", "dual-innovation-price-chart", "dual_innovation_price_history")
packaged_facts = TOPIC_DIR / "core_indices.json"
card_scope = manifest.get("core_cards")
if card_scope:
    facts_path = packaged_facts if packaged_facts.is_file() else repo_root / card_scope["source"]
    if hashlib.sha256(facts_path.read_bytes()).hexdigest() != card_scope["source_sha256"]:
        raise ValueError("核心宽基专题快照摘要不匹配")
else:
    facts_path = packaged_facts if packaged_facts.is_file() else None
facts = json.loads(facts_path.read_text(encoding="utf-8")) if facts_path else None
if card_scope and facts["trade_date"] != card_scope["trade_date"]:
    raise ValueError("核心宽基专题快照日期不一致")
supplemental = None
if facts:
    supplemental_name = f'dual_innovation_{facts["trade_date"]}.json'
    local_supplemental = repo_root / "data/audits/a_share_index_technical_analysis" / supplemental_name
    supplemental_path = TOPIC_DIR / supplemental_name if facts_path == packaged_facts else local_supplemental
    if supplemental_path.is_file():
        supplemental = json.loads(supplemental_path.read_text(encoding="utf-8"))
        if supplemental["trade_date"] != facts["trade_date"] or supplemental["row"]["code"] != "931643":
            raise ValueError("双创50专题回执日期或指数代码不匹配")
        if supplemental_path == local_supplemental:
            raw = repo_root / supplemental["raw"]
            if hashlib.sha256(raw.read_bytes()).hexdigest() != supplemental["raw_sha256"]:
                raise ValueError("双创50原始行情摘要不匹配")
payoffs = {}
moving_averages = {}
payoff_path = TOPIC_DIR / "core_index_payoffs.json"
if facts:
    facts_digest = hashlib.sha256(facts_path.read_bytes()).hexdigest()
    if facts_path == packaged_facts and payoff_path.is_file():
        payoff_document = json.loads(payoff_path.read_bytes())
        if (payoff_document['trade_date'] != facts['trade_date']
                or payoff_document['core_cards_sha256'] != facts_digest):
            raise ValueError("宽基赔率与核心宽基卡片快照不匹配")
        payoffs = payoff_document['results']
        moving_averages = payoff_document.get('moving_averages', {})
    elif facts_path != packaged_facts:
        sys.path.insert(0, str(repo_root))
        from scripts.exploration.a_share_index_technical_analysis.payoff import (
            calculate_card_payoffs, card_moving_averages)

        payoffs = calculate_card_payoffs(repo_root, scopes, facts, supplemental)
        moving_averages = card_moving_averages(repo_root, scopes, facts, supplemental)
    payoff_document = dict(trade_date=facts['trade_date'],
                           core_cards_sha256=facts_digest, results=payoffs,
                           moving_averages=moving_averages)

html = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(manifest["topic"])}</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; background: #F8F6F0; color: {INK}; font-family: system-ui, "PingFang SC", "Microsoft YaHei", sans-serif; }}
  main {{ max-width: 1480px; padding: 30px 32px 22px; margin: 0 auto; }}
  h1 {{ font-size: clamp(26px, 3.1vw, 42px); margin: 0 0 9px; line-height: 1.2; letter-spacing: -0.025em; }}
  h2 {{ font-size: clamp(23px, 2.5vw, 32px); margin: 32px 0 9px; line-height: 1.2; letter-spacing: -0.02em; }}
  .subtitle {{ margin: 0; color: {GRAPHITE}; font-size: 14px; }}
  .core-indices > h2 {{ font-size: 20px; margin-top: 22px; }}
  .index-grid {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; margin: 16px 0 32px; }}
  .index-card {{ border: 1px solid {GRID}; border-radius: 8px; background: white; padding: 14px; }}
  .index-card h3 {{ font-size: 17px; margin: 0; }}
  .index-meta {{ color: {GRAPHITE}; font-size: 12px; margin: 5px 0 0; }}
  .index-trend {{ color: {GRAPHITE}; font-size: 13px; font-weight: 650; margin: 12px 0; }}
  .rising .index-trend {{ color: #1B628F; }}
  .falling .index-trend {{ color: #A54514; }}
  .index-card dl {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px; margin: 0; border-top: 1px solid {GRID}; padding-top: 10px; }}
  .index-card .index-hpr {{ grid-template-columns: repeat(2, minmax(0, 1fr)); margin-top: 10px; }}
  .index-hpr > div {{ padding-right: 10px; }}
  .hpr-scale {{ display: block; position: relative; height: 4px; margin: 9px 5px 5px; border-radius: 2px; background: #6BB6E8; }}
  .hpr-marker {{ position: absolute; top: 50%; width: 10px; height: 10px; border-radius: 50%; border: 1px solid #985020; background: #FF7A2F; transform: translate(-50%, -50%); }}
  .hpr-note {{ margin-top: 5px; }}
  .index-card dt {{ color: {GRAPHITE}; font-size: 12px; }}
  .index-card dd {{ margin: 3px 0 0; font-size: 13px; font-weight: 650; font-variant-numeric: tabular-nums; white-space: nowrap; }}
  .panel {{ margin-top: 23px; border: 1px solid {GRID}; border-radius: 8px; background: white; padding: 16px 15px 8px; }}
  .chart {{ height: clamp(475px, 68vh, 660px); margin-top: 5px; }}
  .chart > div {{ height: 100%; }}
  .note {{ padding: 0 8px; margin: 10px 0 6px; color: {GRAPHITE}; font-size: 12px; line-height: 1.7; }}
  @media (max-width: 1220px) {{ .index-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} }}
  @media (max-width: 610px) {{ .index-grid {{ grid-template-columns: 1fr; }} }}
  @media (max-width: 650px) {{ main {{ padding: 20px 10px; }} .panel {{ padding: 12px 1px 6px; }} .subtitle {{ font-size: 12px; }} }}
</style>
</head>
<body>
<main>
  <h1>{escape(manifest["topic"])}</h1>
  <p class="subtitle">{escape(manifest["subtitle"])}</p>
  {render_core_indices(facts, supplemental, card_scope["provenance"] if card_scope else "专题快照", payoffs, moving_averages)}
  <h2>中证500全历史价格轨道</h2>
  <p class="subtitle">{history_caption("000905")}</p>
  <section class="panel" aria-label="中证500价格与上下轨">
    <div class="chart">{plot}</div>
    <p class="note">蓝色上轨连接 2010 年最高收盘点与 {UPPER_2025_DATE} 锚点（非交易日，点位取 {upper_source_date} 收盘）。紫色下轨连接 2010 年最低收盘点与 {LOWER_2025_DATE} 收盘点。虚线延长到最后一个交易日，灰色中轨取上下轨在当日的中间位置。纵轴为对数坐标，上下轨仍按线性价格计算。</p>
  </section>
  <h2 id="csi1000-heading">中证1000全历史价格轨道</h2>
  <p class="subtitle">{history_caption("000852")}</p>
  <section class="panel" aria-labelledby="csi1000-heading">
    <div class="chart">{plot_1000}</div>
    <p class="note">蓝色上轨连接 2019 年最高收盘点 {upper_start_date_1000} 与 {UPPER_2025_DATE} 锚点（非交易日，点位取 {upper_source_date_1000} 收盘）。紫色下轨连接全区间最低收盘点 {dates_1000[lower_start_1000]} 与 2025 年最低收盘点 {lower_anchor_date_1000}。虚线延长到最后一个交易日，灰色中轨取上下轨在当日的中间位置。纵轴为对数坐标，上下轨仍按线性价格计算。</p>
  </section>
  {star_panel}
  {dual_panel}
</main>
</body>
</html>
"""
dest = args.output or repo_root / "data/audits/a_share_index_technical_analysis" / HTML_FILENAME
dest.parent.mkdir(parents=True, exist_ok=True)
html_tmp = dest.with_name(f".{dest.name}.{os.getpid()}.tmp")
archive_tmp = None
archive_path = None
try:
    html_tmp.write_text(html, encoding="utf-8")
    if args.package:
        topic_name = manifest["topic"]
        archive_path = dest.with_name(f"{topic_name}.zip")
        archive_tmp = archive_path.with_name(f".{archive_path.name}.{os.getpid()}.tmp")
        with ZipFile(archive_tmp, "w", compression=ZIP_DEFLATED) as archive:
            archive.write(html_tmp, f"{topic_name}/{HTML_FILENAME}")
            for filename in ("README.md", "generate.py"):
                archive.write(TOPIC_DIR / filename, f"{topic_name}/{filename}")
            archive.writestr(f"{topic_name}/sources.json", manifest_bytes)
            if facts is not None:
                archive.write(facts_path, f"{topic_name}/core_indices.json")
                archive.writestr(f"{topic_name}/core_index_payoffs.json",
                                 json.dumps(payoff_document, ensure_ascii=False, indent=2))
            if supplemental is not None:
                archive.write(supplemental_path, f"{topic_name}/{supplemental_path.name}")
    os.replace(html_tmp, dest)
    if archive_path is not None:
        os.replace(archive_tmp, archive_path)
finally:
    html_tmp.unlink(missing_ok=True)
    if archive_tmp is not None:
        archive_tmp.unlink(missing_ok=True)
print(f"{dest} ({dest.stat().st_size:,} bytes)")
if archive_path is not None:
    print(f"{archive_path} ({archive_path.stat().st_size:,} bytes)")
