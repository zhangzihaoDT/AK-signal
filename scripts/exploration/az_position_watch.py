"""Render a local AZ holdings report from a dated, reviewed closing-price snapshot."""
from argparse import ArgumentParser
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from html import escape
import json
from pathlib import Path


INDUSTRIES = {
    "000933.SZ": "有色",
    "000807.SZ": "有色",
    "1378.HK": "有色",
    "2600.HK": "有色",
    "002128.SZ": "煤炭",
    "603379.SH": "化工",
    "440.HK": "金融",
}
INDUSTRY_COLORS = {"有色": "#6bb6e8", "煤炭": "#708490", "化工": "#ff9b63", "金融": "#8fc7b8"}


def money(value):
    return f"{value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}"


def ma200_cell(row, bars, trade_date):
    if not bars:
        return "缺少日线"
    observations = sorted(
        (datetime.fromisoformat(bar["timestamp"]).date().isoformat(), Decimal(bar["close"]))
        for bar in bars
    )
    dates, closes = zip(*observations[-200:])
    current = Decimal(row["close"])
    if (dates[-1] != trade_date or closes[-1] != current or len(set(dates)) != len(dates)
            or any(not price.is_finite() or price <= 0 for price in closes)):
        return "日线校验失败"
    if len(closes) < 200:
        return "不足 200 条日线"
    average = sum(closes) / 200
    gap = current - average
    return f"{gap:+.3f}（{gap / average:+.2%}）<small>MA200 {average:.3f}</small>"


def industry_treemap(positions, values, stock_total):
    groups = {}
    for row, value in zip(positions, values):
        industry = INDUSTRIES.get(row["symbol"], "未分类")
        groups.setdefault(industry, []).append((row["name"], value))
    totals = [(industry, sum(value for _, value in members), members)
              for industry, members in groups.items()]
    totals.sort(key=lambda group: group[1], reverse=True)
    tiles = []
    legend = []
    for industry, total, members in totals:
        color = INDUSTRY_COLORS.get(industry, "#ccd6dc")
        weight = total / stock_total
        label = f"{industry} {weight:.2%}"
        tiles.append(f'<div class="industry-tile" style="background:{color}" title="{label}"></div>')
        names = "、".join(escape(name) for name, _ in members)
        legend.append(f'<li style="--industry-color:{color}"><strong>{label}</strong>'
                      f'<span>{money(total)} 元</span><small>{names}</small></li>')
    major = totals[0][1]
    tail = stock_total - major
    columns = f"{major}fr {tail}fr" if tail else "1fr"
    side = ""
    if tail:
        tracks = " ".join(f"{total}fr" for _, total, _ in totals[1:])
        side = f'<div class="industry-side" style="grid-template-rows:{tracks}">{"".join(tiles[1:])}</div>'
    return f"""<section aria-labelledby="industry-title">
<h2 id="industry-title">一级行业持仓拼图</h2>
<p class="meta">面积按人民币股票市值占比计算，现金单列。行业采用主营业务研究映射。</p>
<div class="industry-map" style="grid-template-columns:{columns}" aria-hidden="true">{tiles[0]}{side}
<span class="industry-major">{totals[0][0]} <strong>{major / stock_total:.2%}</strong></span></div>
<ul class="industry-legend">{''.join(legend)}</ul>
</section>"""


def render(snapshot, daily_bars=None):
    trade_date = date.fromisoformat(snapshot["trade_date"]).isoformat()
    cash = Decimal(snapshot["cash_cny"])
    reported = Decimal(snapshot["reported_stock_value_cny"])
    midpoint = Decimal(snapshot["hkd_cny_midpoint"])
    positions = snapshot["positions"]
    history = {}
    history_link = ""
    if daily_bars is not None:
        if (daily_bars["trade_date"] != trade_date or daily_bars["source"] != "Longbridge"
                or daily_bars["adjust_type"] != "ForwardAdjust"):
            raise ValueError("Daily bars date or price basis does not match the valuation")
        history = daily_bars["bars"]
        history_link = ' · <a href="daily_bars.json">长桥日线快照</a>'
    native_values = [Decimal(row["close"]) * row["shares"] for row in positions]
    hkd = sum(value for row, value in zip(positions, native_values) if row["symbol"].endswith(".HK"))
    cny = sum(native_values) - hkd
    if hkd <= 0 or reported <= cny or midpoint <= 0:
        raise ValueError("Invalid stock subtotals or HKD exchange rate")
    implied = ((reported - cny) / hkd).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    stock_total = cny + hkd * implied
    midpoint_total = cny + hkd * midpoint
    values = [native * implied if row["symbol"].endswith(".HK") else native
              for row, native in zip(positions, native_values)]
    rows = []
    for row, native, value in zip(positions, native_values, values):
        is_hk = row["symbol"].endswith(".HK")
        weight = value / stock_total * 100
        currency = "HKD" if is_hk else "CNY"
        rows.append(f"""<tr><th scope="row">{escape(row['name'])}
          <small>{escape(row['symbol'])}</small></th><td>{row['shares']:,}</td>
          <td>{escape(row['close'])} <small>{currency}</small></td>
          <td>{money(native)} <small>{currency}</small></td><td>{money(value)}</td>
          <td>{weight:.2f}%</td><td>{ma200_cell(row, history.get(row['symbol']), trade_date)}</td></tr>""")

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AZ 仓位观察</title>
<style>
:root {{ color-scheme: light; --ink:#253746; --muted:#556270; --line:#d7e2e8;
  --bg:#f8f6f0; --sky:#6bb6e8; --signal:#ff7a2f; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; color:var(--ink); background:var(--bg);
  font:16px/1.65 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif; }}
main {{ max-width:1120px; margin:auto; padding:36px clamp(16px,4vw,48px) 56px; }}
a {{ color:#175982; }}
h1 {{ font-size:clamp(30px,5vw,46px); margin:12px 0 0; }}
h2 {{ font-size:21px; margin:0 0 12px; }}
p {{ margin:0 0 12px; }}
.meta, small, dt {{ color:var(--muted); }}
dl {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr)); gap:1px;
  background:var(--line); border:1px solid var(--line); margin:24px 0 32px; }}
dl div {{ padding:16px; background:#fff; border-top:3px solid var(--sky); }}
dl div:first-child {{ border-top-color:var(--signal); }}
dd {{ margin:4px 0 0; font-weight:650; font-size:25px; }}
.scroll {{ overflow-x:auto; border:1px solid var(--line); background:#fff; }}
table {{ width:100%; border-collapse:collapse; }}
th,td {{ padding:10px 14px; text-align:right; white-space:nowrap; border-bottom:1px solid var(--line); }}
th:first-child {{ text-align:left; }}
thead,tfoot {{ background:#edf6fb; }}
tbody th small, tbody td:last-child small {{ display:block; }}
td,dd {{ font-variant-numeric:tabular-nums; }}
section + section {{ margin-top:28px; }}
.industry-map {{ display:grid; position:relative; height:clamp(160px,25vw,260px); }}
.industry-side {{ display:grid; min-width:0; }}
.industry-tile {{ box-shadow:inset 0 0 0 1px #fff; }}
.industry-major {{ position:absolute; left:16px; top:14px; color:#173649; }}
.industry-major strong {{ font-size:clamp(22px,3vw,34px); margin-left:6px; }}
.industry-legend {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(190px,1fr));
  gap:8px; list-style:none; padding:0; margin:10px 0 0; }}
.industry-legend li {{ background:#fff; border-left:4px solid var(--industry-color); padding:8px 12px; }}
.industry-legend span,.industry-legend small {{ display:block; }}
</style>
</head>
<body><main>
<a href="../../../../dashboards/index.html">本地看板目录</a>
<h1>AZ 仓位观察</h1>
<p class="meta">估值日 <time datetime="{trade_date}">{trade_date}</time> · {len(positions)} 只股票 · 人民币计价</p>
<dl>
  <div><dt>总资产（元）</dt><dd>{money(stock_total + cash)}</dd></div>
  <div><dt>股票市值（元）</dt><dd>{money(stock_total)}</dd></div>
  <div><dt>现金（元）</dt><dd>{money(cash)}</dd></div>
</dl>
{industry_treemap(positions, values, stock_total)}
<section>
<h2 id="positions">持仓明细</h2>
<div class="scroll" tabindex="0" role="region" aria-labelledby="positions">
<table>
<thead><tr><th scope="col">股票</th><th scope="col">股数</th><th scope="col">收盘价</th>
<th scope="col">原币市值</th><th scope="col">折合人民币</th><th scope="col">股票仓内权重</th>
<th scope="col">当前价格和 MA200 价格的差距</th></tr></thead>
<tbody>{''.join(rows)}</tbody>
<tfoot><tr><th scope="row" colspan="4">股票合计</th><td>{money(stock_total)}</td><td>100%</td><td>—</td></tr></tfoot>
</table>
</div>
<p class="meta">MA200 取截至估值日的最近 200 条长桥前复权日线收盘价的算术均值，末日价格与当日不复权收盘价核对。差距为收盘价减 MA200，按原币显示，百分比以 MA200 为分母。{history_link}</p>
</section>
<section>
<h2>估值与对账</h2>
<p>A 股小计 {money(cny)} 元，港股小计 {money(hkd)} 港元。港股按对账汇率 {implied} 元人民币／港元折算，与所报股票市值 {money(reported)} 元相差 {money(stock_total - reported)} 元。</p>
<p>对账汇率由所报股票市值反推，券商换算口径待核实。按当日中间价 {midpoint} 折算，股票市值为 {money(midpoint_total)} 元，较所报市值相差 {money(midpoint_total - reported)} 元。</p>
<p class="meta">持仓、现金及对账金额由用户提供。收盘价来自 {escape(snapshot['price_source'])}。<a href="{escape(snapshot['fx_source'], quote=True)}">当日人民币汇率中间价</a> · <a href="snapshot.json">本地估值输入</a></p>
</section>
</main></body></html>
"""


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True, type=Path)
    args = parser.parse_args()
    snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
    trade_date = date.fromisoformat(snapshot["trade_date"])
    if args.snapshot.parent.name != trade_date.strftime("%Y%m%d"):
        parser.error("Snapshot folder must match trade_date in YYYYMMDD format")
    path = args.snapshot.with_name("az_position_watch.html")
    history_path = args.snapshot.with_name("daily_bars.json")
    history = json.loads(history_path.read_text(encoding="utf-8")) if history_path.is_file() else None
    path.write_text(render(snapshot, history), encoding="utf-8")
    print(path)


if __name__ == "__main__":
    main()
