"""Build an offline EV-industry ETF history dashboard from the accepted local snapshot."""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
SOURCE = ROOT / "data/sources/etf_adjusted/v1.1/watchlist_daily_750k/latest"
OUTPUT = ROOT / "data/audits/new_energy_industry_watch/new_energy_industry_watch.html"
ASSETS = (
    {"code": "562800", "symbol": "562800.SH", "name": "稀有金属ETF嘉实", "legend": "1. 上游·原材料：稀有金属ETF嘉实（562800）", "group": "core", "color": "#174A7C"},
    {"code": "159755", "symbol": "159755.SZ", "name": "电池ETF广发", "legend": "2. 中游·电气化：电池ETF广发（159755）", "group": "core", "color": "#2D8BBF"},
    {"code": "159323", "symbol": "159323.SZ", "name": "港股通汽车ETF华夏", "legend": "3. 中游·整车与智能化：港股通汽车ETF华夏（159323）", "group": "core", "color": "#80579B"},
    {"code": "159888", "symbol": "159888.SZ", "name": "智能汽车ETF华夏", "legend": "3.（备选）中游·整车与智能化：智能汽车ETF华夏（159888）", "group": "optional", "color": "#B45B4A"},
    {"code": "159611", "symbol": "159611.SZ", "name": "电力ETF广发", "legend": "4. 下游·能源消费：电力ETF广发（159611）", "group": "core", "color": "#D79A36"},
    {"code": "589070", "symbol": "589070.SH", "name": "科创芯片设计ETF天弘", "legend": "5. （备选）智能化补充观察：科创芯片设计ETF天弘（589070）", "group": "optional", "color": "#39846B"},
)


def load_data() -> dict:
    release = json.loads((SOURCE / "release.json").read_text(encoding="utf-8"))
    if release.get("status") != "ACCEPTED":
        raise ValueError("Latest ETF watchlist release is not accepted")
    target_date = release["trade_date"]
    from src.etf_signal.data_source import fetch_etf_hist

    series = []
    for asset in ASSETS:
        frame = fetch_etf_hist(
            asset["code"],
            start_date="20000101",
            end_date=target_date.replace("-", ""),
            sources=("em", "sina"),
        )
        required = {"date", "close", "fund_code", "price_provider", "price_endpoint", "series_price_basis"}
        if frame.empty or not required.issubset(frame.columns):
            raise ValueError(f"ETF history unavailable or incomplete: {asset['code']}")
        if set(frame["fund_code"].dropna().astype(str)) != {asset["code"]}:
            raise ValueError(f"ETF history identity mismatch: {asset['code']}")
        providers = set(frame["price_provider"].dropna().astype(str))
        endpoints = set(frame["price_endpoint"].dropna().astype(str))
        bases = set(frame["series_price_basis"].dropna().astype(str))
        if len(providers) != 1 or len(endpoints) != 1 or bases != {"unadjusted"}:
            raise ValueError(f"Mixed or unexpected ETF source/basis: {asset['code']}")
        frame = frame.sort_values("date")
        if frame["date"].duplicated().any() or frame["close"].isna().any() or frame["close"].le(0).any():
            raise ValueError(f"Invalid ETF daily history: {asset['code']}")
        rows = [
            {"date": row.date.strftime("%Y-%m-%d"), "close": float(row.close)}
            for row in frame.itertuples(index=False)
        ]
        if rows[-1]["date"] != target_date:
            raise ValueError(
                f"ETF history ends {rows[-1]['date']} before required snapshot {target_date}: {asset['code']}"
            )
        series.append({
            **asset,
            "rows": rows,
            "start": rows[0]["date"],
            "end": rows[-1]["date"],
            "latest": rows[-1]["close"],
            "count": len(rows),
            "priceBasis": "未复权收盘",
            "priceProvider": next(iter(providers)),
            "priceEndpoint": next(iter(endpoints)),
        })
    return {
        "asOf": target_date,
        "builtAt": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z"),
        "series": series,
        "sourceAdapter": "src.etf_signal.data_source.fetch_etf_hist",
    }


def render(payload: dict) -> str:
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    page = r"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light">
  <title>新能源汽车产业观察 · ETF 历史范围</title>
  <style>
    :root { color-scheme:light; --blue:#174A7C; --deep:#06213D; --pale:#DDEFF8; --cream:#FFF9EF; --gold:#D79A36; --text:#1F2D3D; --muted:#6B7C8F; --line:#E4EDF2; }
    * { box-sizing:border-box; }
    body { margin:0; color:var(--text); background:linear-gradient(150deg,#F1F8FC 0%,var(--cream) 88%); font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",sans-serif; }
    .page { width:min(1120px,calc(100% - 32px)); margin:auto; padding:38px 0 34px; }
    header { display:flex; justify-content:space-between; gap:20px; align-items:flex-start; margin-bottom:22px; }
    .eyebrow { color:var(--blue); font-size:12px; font-weight:750; letter-spacing:.12em; }
    h1 { margin:9px 0 8px; color:var(--deep); font-size:clamp(30px,5vw,46px); letter-spacing:-.04em; }
    .intro { max-width:760px; margin:0; color:var(--muted); line-height:1.75; font-size:14px; }
    .brand { display:grid; place-items:center; flex:none; width:45px; height:45px; border:1px solid #C8DFEB; border-radius:15px 12px 16px 11px; background:white; color:var(--blue); font-weight:800; box-shadow:2px 3px 0 var(--pale); transform:rotate(-3deg); }
    .notice { margin:18px 0; padding:12px 15px; border:1px solid #EADBBF; border-radius:12px; background:var(--cream); color:#755629; font-size:12px; line-height:1.7; }
    .section-title { margin:25px 0 12px; color:var(--deep); font-size:18px; }
    .assets { display:grid; grid-template-columns:repeat(5,minmax(0,1fr)); gap:10px; }
    .asset { min-height:130px; padding:14px; border:1px solid var(--line); border-radius:14px; background:#FFF; }
    .asset-top { display:flex; justify-content:space-between; gap:6px; align-items:center; }
    .asset-code { color:var(--blue); font-size:11px; font-weight:750; }
    .asset h3 { margin:11px 0 5px; font-size:13px; line-height:1.4; }
    .asset-data { color:var(--muted); font-size:11px; line-height:1.7; }
    .asset.optional { border-style:dashed; background:#FCFDFC; }
    .chart-card { overflow:hidden; padding:18px 18px 8px; border:1px solid var(--line); border-radius:16px; background:#FFF; box-shadow:0 12px 30px #174A7C0D; }
    .controls { display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px; }
    .ranges,.toggles { display:flex; align-items:center; flex-wrap:wrap; gap:8px; }
    button { border:1px solid #D7E4EA; border-radius:8px; padding:7px 12px; background:#FFF; color:var(--blue); cursor:pointer; font:inherit; font-size:12px; font-weight:600; }
    button[aria-pressed="true"] { border-color:var(--blue); background:var(--blue); color:white; }
    .toggles label { display:inline-flex; align-items:center; gap:5px; color:var(--muted); font-size:11px; cursor:pointer; }
    .track-toggle { white-space:nowrap; }
    .track-swatch { width:18px; border-top:2px dashed #06213D; }
    .track-window { border:1px solid #D7E4EA; border-radius:8px; padding:6px 8px; color:var(--blue); background:#FFF; font:inherit; font-size:11px; }
    input { accent-color:var(--blue); }
    .chart-meta { display:flex; justify-content:space-between; gap:12px; margin:12px 2px 0; color:var(--muted); font-size:11px; }
    .chart-wrap { position:relative; }
    #chart { display:block; width:100%; height:auto; min-height:300px; margin:4px 0 0; overflow:visible; touch-action:pan-y; }
    .gridline { stroke:#EAF0F3; stroke-width:1; } .axis { fill:#778797; font-size:11px; }
    .series-path { fill:none; stroke-width:1.55; stroke-linecap:round; stroke-linejoin:round; }
    .track-path { fill:none; stroke-width:1.35; stroke-dasharray:4 4; opacity:.72; pointer-events:none; }
    .crosshair { stroke:#6B7C8F; stroke-width:1; stroke-dasharray:4 4; pointer-events:none; }
    .pointer-mark { stroke:#FFF; stroke-width:1.5; pointer-events:none; }
    .plot-overlay { fill:transparent; pointer-events:all; }
    .tooltip { position:absolute; z-index:2; width:max-content; max-width:min(370px,calc(100% - 12px)); padding:10px 12px;
      border:1px solid #D7E4EA; border-radius:10px; background:#FFFEFCF5; box-shadow:0 8px 22px #06213D20;
      color:var(--text); font-size:11px; line-height:1.45; pointer-events:none; }
    .tooltip[hidden] { display:none; }
    .tooltip-date { margin-bottom:6px; color:var(--deep); font-weight:750; }
    .tooltip-row { padding:5px 0; border-top:1px solid #EDF1F3; }
    .tooltip-name { display:flex; align-items:center; gap:6px; font-weight:650; }
    .tooltip-swatch { width:8px; height:8px; flex:none; border-radius:50%; }
    .tooltip-values { margin:2px 0 0 14px; color:var(--muted); font-variant-numeric:tabular-nums; }
    .chart-note { margin:4px 2px 10px; color:var(--muted); font-size:11px; line-height:1.7; }
    .empty { fill:var(--muted); font-size:14px; }
    .method { margin-top:17px; padding:16px 18px; border:1px solid var(--line); border-radius:14px; background:#FFFFFFD9; }
    .method h2 { margin:0 0 8px; color:var(--deep); font-size:15px; }
    .method p { margin:5px 0; color:var(--muted); font-size:11px; line-height:1.75; overflow-wrap:anywhere; }
    .method a { color:var(--blue); }
    footer { display:flex; justify-content:space-between; flex-wrap:wrap; gap:8px; margin-top:17px; color:var(--muted); font-size:10px; }
    @media(max-width:950px) { .assets{grid-template-columns:repeat(3,minmax(0,1fr));} }
    @media(max-width:620px) { .page{width:calc(100% - 22px);padding-top:24px;} .assets{grid-template-columns:repeat(2,minmax(0,1fr));} .asset{min-height:120px;padding:11px;} .chart-card{padding:13px 10px 6px;} #chart{min-height:260px;} }
    @media(prefers-reduced-motion:reduce) { *,*::before,*::after{scroll-behavior:auto!important;transition-duration:.01ms!important;} }
  </style>
</head>
<body>
<main class="page">
  <header><div>
    <div class="eyebrow">AKsignal · THEME WATCH</div>
    <h1>新能源汽车产业观察</h1>
    <p class="intro">以四支核心 ETF 和一支备选 ETF 观察新能源汽车产业相关资产的历史走势。这是一组研究视角，不代表完整产业链或投资组合。</p>
  </div><div class="brand" aria-label="ZH mark">ZH</div></header>
  <div class="notice"><strong>行情快照截至 __ASOF__。</strong>六支 ETF 均使用未复权日收盘价；每支 ETF 固定以完整历史首个有效收盘价为归一化基准。区间按钮只改变可见时间窗口，不重置指数起点。未复权价格不含分红再投资，不等同于总回报。</div>
  <h2 class="section-title">观察对象</h2>
  <section id="assets" class="assets" aria-label="专题 ETF 列表"></section>
  <h2 class="section-title">历史走势对比</h2>
  <section class="chart-card" aria-label="ETF 历史走势">
    <div class="controls">
      <div class="ranges" role="group" aria-label="选择历史区间">
        <button type="button" data-range="90" aria-pressed="false">近 3 个月</button>
        <button type="button" data-range="180" aria-pressed="false">近 6 个月</button>
        <button type="button" data-range="365" aria-pressed="true">近 1 年</button>
        <button type="button" data-range="all" aria-pressed="false">全部历史</button>
      </div>
      <div class="toggles" aria-label="选择观察对象">
        <label class="track-toggle"><input id="show-tracks" type="checkbox" checked><span class="track-swatch" aria-hidden="true"></span>显示年化 6% 轨道线</label>
        <label for="track-window">低点窗口
          <select id="track-window" class="track-window" aria-label="选择轨道线低点窗口">
            <option value="120" selected>120 个交易日</option>
            <option value="250">250 个交易日</option>
          </select>
        </label>
      </div>
    </div>
    <div class="chart-meta"><span id="range-label"></span><span>未复权价格指数（全历史首值 = 100）· 对数轴 · 虚线：各 ETF 年化 +6% 轨道线</span></div>
    <div class="chart-wrap">
      <svg id="chart" viewBox="0 0 1000 450" role="img" aria-label="ETF 区间归一化历史走势图；移动指针查看当日数据" tabindex="0"></svg>
      <div id="chart-tooltip" class="tooltip" role="status" aria-live="polite" hidden></div>
    </div>
    <p class="chart-note">在图表绘图区移动指针或点击日期，可查看当日收盘价、日变动和累计指数；方向键也可逐日查看。开启轨道线时，每条虚线锚定该 ETF 完整历史前 120 或 250 个有效交易日窗口内的最低收盘点（不足时使用全部可用日），从该点按年化 6% 复合增长。切换观察窗口不会改变价格指数基准或轨道线锚点。纵轴为对数刻度，相同的垂直距离代表相同的比例变化；缺失行情不补值。</p>
  </section>
  <section class="method">
    <h2>口径与边界</h2>
    <p id="method"></p>
    <p>价格口径：未复权收盘价（close_only），不含分红再投资；每支 ETF 单独调用东方财富优先、新浪回退的历史日行情路由，不在单条序列内拼接来源。各 ETF 实际数据源与接口列于本节，历史起止日期见对象卡片。此页面用于历史观察，不构成收益承诺、因果结论或交易建议。</p>
    <p>本专题映射关系：562800 对应上游·原材料，159755 对应中游·电气化，159323 对应中游·整车与智能化，159611 对应下游·能源消费；备选 589070 用于智能化补充观察。该映射是研究分类，不代表基金指数成分穿透核验或产业因果关系。</p>
    <p>纳入 159888 作为整车与智能化备选的原因：该基金跟踪中证智能汽车主题指数（930721）。参见<a href="https://static.cninfo.com.cn/finalpage/2026-05-29/1225335099.PDF" target="_blank" rel="noreferrer">华夏基金公开资料</a>与<a href="https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/indices/detail/files/zh_CN/441_930721_Index_Methodology_cn.pdf" target="_blank" rel="noreferrer">中证指数编制方案</a>。</p>
  </section>
  <footer><span>本地离线专题 · 行情数据未上传</span><span id="build-info"></span></footer>
</main>
<script>
const DATA = __DATA__;
const svg = document.getElementById("chart");
const chartWrap = document.querySelector(".chart-wrap");
const tooltip = document.getElementById("chart-tooltip");
const showTracks = document.getElementById("show-tracks");
const trackWindow = document.getElementById("track-window");
const ns = "http://www.w3.org/2000/svg";
let range = 365;
let currentPlot = null;
const selected = new Set(DATA.series.filter(item => item.group === "core").map(item => item.code));
const fmt = value => new Intl.NumberFormat("zh-CN", {maximumFractionDigits: 3}).format(value);
function el(tag, attrs={}, text="") {
  const node=document.createElementNS(ns,tag);
  for(const [key,value] of Object.entries(attrs)) node.setAttribute(key,value);
  if(text) node.textContent=text;
  return node;
}
function makeCards() {
  const host=document.getElementById("assets");
  DATA.series.forEach(item => {
    const card=document.createElement("article");
    card.className=`asset ${item.group === "optional" ? "optional" : ""}`;
    const fullReturn=(item.rows.at(-1).close/item.rows[0].close-1)*100;
    card.innerHTML=`<div class="asset-top"><span class="asset-code">${item.code}</span>${item.group === "optional" ? '<span class="asset-code">备选</span>' : ''}</div>
      <h3>${item.name}</h3><div class="asset-data">行情截至 ${item.end}<br>历史起点 ${item.start} · 收盘 ${fmt(item.latest)} · 全历史 ${fullReturn>=0?"+":""}${fullReturn.toFixed(1)}%</div>`;
    host.appendChild(card);
  });
  const toggles=document.querySelector(".toggles");
  DATA.series.forEach(item => {
    const label=document.createElement("label");
    const checkbox=document.createElement("input");
    checkbox.type="checkbox"; checkbox.checked=selected.has(item.code);
    checkbox.setAttribute("aria-label",item.legend);
    checkbox.addEventListener("change",()=>{checkbox.checked?selected.add(item.code):selected.delete(item.code);draw();});
    const swatch=document.createElement("span");
    swatch.style.cssText=`width:9px;height:9px;border-radius:50%;background:${item.color};display:inline-block`;
    label.append(checkbox,swatch,document.createTextNode(item.legend));
    toggles.appendChild(label);
  });
}
function draw() {
  svg.replaceChildren();
  tooltip.hidden = true;
  currentPlot = null;
  const W=1000,H=450,L=74,R=22,T=20,B=48,PW=W-L-R,PH=H-T-B;
  const selectedSeries=DATA.series.filter(s=>selected.has(s.code));
  if(!selectedSeries.length) {
    document.getElementById("range-label").textContent="无已选数据";
    svg.appendChild(el("text",{x:W/2,y:H/2,"text-anchor":"middle",class:"empty"},"请选择至少一支 ETF"));
    return;
  }
  const allDates=selectedSeries.flatMap(s=>s.rows.map(r=>r.date)).sort();
  const end=allDates.at(-1);
  let start;
  if(range==="all") start=allDates[0];
  else { const d=new Date(`${end}T00:00:00Z`); d.setUTCDate(d.getUTCDate()-Number(range)); start=d.toISOString().slice(0,10); }
  const visible=selectedSeries.map(s=>({
    ...s,
    allRows:s.rows,
    baseClose:s.rows[0].close,
    rows:s.rows.filter(r=>r.date>=start&&r.date<=end),
  })).filter(s=>s.rows.length);
  document.getElementById("range-label").textContent=`${start} — ${end}`;
  if(!visible.length) { svg.appendChild(el("text",{x:W/2,y:H/2,"text-anchor":"middle",class:"empty"},"请选择至少一支 ETF")); return; }
  const startMs=Date.parse(`${start}T00:00:00Z`), endMs=Date.parse(`${end}T00:00:00Z`);
  const values=visible.flatMap(s=>s.rows.map(r=>r.close/s.baseClose*100));
  const anchorWindowDays=Number(trackWindow.value);
  const trackAnchors=showTracks.checked?new Map(visible.map(s=>{
    const first=s.allRows[0];
    const anchorWindow=s.allRows.slice(0,anchorWindowDays);
    const anchor=anchorWindow.reduce((lowest,row)=>row.close<lowest.close?row:lowest,first);
    const anchorIndex=anchor.close/s.baseClose*100;
    return [s.code,{
      anchor,
      anchorIndex,
      anchorMs:Date.parse(`${anchor.date}T00:00:00Z`),
      lastMs:Date.parse(`${s.allRows.at(-1).date}T00:00:00Z`),
    }];
  })):new Map();
  const yearMs=365.25*24*60*60*1000;
  const trackValues=[...trackAnchors.values()].flatMap(track=>{
    const firstVisibleMs=Math.max(startMs,track.anchorMs);
    const lastVisibleMs=Math.min(endMs,track.lastMs);
    if(firstVisibleMs>lastVisibleMs) return [];
    return [
      track.anchorIndex*Math.pow(1.06,(firstVisibleMs-track.anchorMs)/yearMs),
      track.anchorIndex*Math.pow(1.06,(lastVisibleMs-track.anchorMs)/yearMs),
    ];
  });
  const logMin=Math.min(Math.log(Math.min(...values)),...trackValues.map(value=>Math.log(value)))-0.04;
  const logMax=Math.max(Math.log(Math.max(...values)),...trackValues.map(value=>Math.log(value)))+0.04;
  const y=v=>T+(logMax-Math.log(v))/(logMax-logMin)*PH;
  const x=date=>L+(Date.parse(`${date}T00:00:00Z`)-startMs)/(endMs-startMs||1)*PW;
  const xTime=time=>L+(time-startMs)/(endMs-startMs||1)*PW;
  for(let i=0;i<=5;i++){
    const v=Math.exp(logMin+(logMax-logMin)*i/5), yy=y(v);
    svg.appendChild(el("line",{x1:L,y1:yy,x2:W-R,y2:yy,class:"gridline"}));
    svg.appendChild(el("text",{x:L-12,y:yy+4,"text-anchor":"end",class:"axis"},v.toFixed(1)));
  }
  for(let i=0;i<=5;i++){
    const d=new Date(startMs+(endMs-startMs)*i/5).toISOString().slice(0,10);
    const xx=L+PW*i/5;
    svg.appendChild(el("line",{x1:xx,y1:T,x2:xx,y2:T+PH,class:"gridline",opacity:".35"}));
    svg.appendChild(el("text",{x:xx,y:H-19,"text-anchor":"middle",class:"axis"},d.slice(0,7)));
  }
  if(showTracks.checked) {
    visible.forEach(s=>{
      const {anchor,anchorIndex,anchorMs,lastMs}=trackAnchors.get(s.code);
      const trackStartMs=Math.max(startMs,anchorMs);
      const trackEndMs=Math.min(endMs,lastMs);
      if(trackStartMs>trackEndMs) return;
      const trackStartValue=anchorIndex*Math.pow(1.06,(trackStartMs-anchorMs)/yearMs);
      const trackEndValue=anchorIndex*Math.pow(1.06,(trackEndMs-anchorMs)/yearMs);
      const track=el("path",{
        d:`M${xTime(trackStartMs).toFixed(2)},${y(trackStartValue).toFixed(2)}L${xTime(trackEndMs).toFixed(2)},${y(trackEndValue).toFixed(2)}`,
        class:"track-path",
        stroke:s.color,
      });
      track.appendChild(el("title",{},`${s.code} 前${anchorWindowDays}个交易日低点起算的年化 6% 轨道线：${anchor.date}`));
      svg.appendChild(track);
    });
  }
  const markByCode = new Map();
  visible.forEach(s=>{
    const pts=s.rows.map(r=>({x:x(r.date),y:y(r.close/s.baseClose*100),date:r.date,value:r.close/s.baseClose*100}));
    const path=el("path",{d:pts.map((p,i)=>`${i?"L":"M"}${p.x.toFixed(2)},${p.y.toFixed(2)}`).join(" "),class:"series-path",stroke:s.color});
    svg.appendChild(path);
    pts.forEach((p,i)=>{ if(i===pts.length-1||i%20===0){const c=el("circle",{cx:p.x,cy:p.y,r:i===pts.length-1?2.5:1.3,fill:s.color,opacity:i===pts.length-1?"1":".3"}); c.appendChild(el("title",{},`${p.date} · ${s.code} · ${p.value.toFixed(2)}`)); svg.appendChild(c);} });
    const rowByDate = new Map(s.allRows.map((row,i)=>[row.date,{
      ...row,
      dayChange:i===0?null:row.close/s.allRows[i-1].close-1,
    }]));
    s.rowByDate = rowByDate;
    s.indexByDate = new Map(pts.map(point=>[point.date,point.value]));
    const mark=el("circle",{r:4,fill:s.color,class:"pointer-mark",visibility:"hidden"});
    svg.appendChild(mark);
    markByCode.set(s.code,mark);
  });
  const crosshair=el("line",{x1:L,x2:L,y1:T,y2:T+PH,class:"crosshair",visibility:"hidden"});
  svg.appendChild(crosshair);
  const overlay=el("rect",{x:L,y:T,width:PW,height:PH,class:"plot-overlay","aria-hidden":"true"});
  svg.appendChild(overlay);
  currentPlot={W,L,R,T,PH,PW,startMs,endMs,x,y,visible,dates:[...new Set(visible.flatMap(s=>s.rows.map(r=>r.date)))].sort(),crosshair,markByCode};
}
function nearestDate(dates, target) {
  let low=0, high=dates.length-1;
  while(low<high) {
    const mid=Math.floor((low+high)/2);
    if(Date.parse(`${dates[mid]}T00:00:00Z`)<target) low=mid+1;
    else high=mid;
  }
  if(low===0) return dates[0];
  const before=Date.parse(`${dates[low-1]}T00:00:00Z`);
  const after=Date.parse(`${dates[low]}T00:00:00Z`);
  return target-before<=after-target?dates[low-1]:dates[low];
}
function showTooltip(date, clientX, clientY) {
  if(!currentPlot) return;
  const plot=currentPlot;
  const lineX=plot.x(date);
  plot.crosshair.setAttribute("x1",lineX);
  plot.crosshair.setAttribute("x2",lineX);
  plot.crosshair.setAttribute("visibility","visible");
  tooltip.replaceChildren();
  const heading=document.createElement("div");
  heading.className="tooltip-date";
  heading.textContent=date;
  tooltip.appendChild(heading);
  plot.visible.forEach(series=>{
    const row=series.rowByDate.get(date);
    const item=document.createElement("div");
    item.className="tooltip-row";
    const label=document.createElement("div");
    label.className="tooltip-name";
    const swatch=document.createElement("span");
    swatch.className="tooltip-swatch";
    swatch.style.backgroundColor=series.color;
    const name=document.createElement("span");
    name.textContent=`${series.code} · ${series.name}${series.priceBasis==="未复权收盘"?"（未复权）":""}`;
    label.append(swatch,name);
    item.appendChild(label);
    const values=document.createElement("div");
    values.className="tooltip-values";
    if(row) {
      const daily=row.dayChange===null?"—":`${row.dayChange>=0?"+":""}${(row.dayChange*100).toFixed(2)}%`;
      const index=series.indexByDate.get(date);
      values.textContent=`收盘 ${fmt(row.close)}　日变动 ${daily}　累计指数 ${index?.toFixed(2)??"—"}`;
      plot.markByCode.get(series.code).setAttribute("cx",plot.x(date));
      plot.markByCode.get(series.code).setAttribute("cy",plot.y(index));
      plot.markByCode.get(series.code).setAttribute("visibility","visible");
    } else {
      values.textContent="当日无数据";
      plot.markByCode.get(series.code).setAttribute("visibility","hidden");
    }
    item.appendChild(values);
    tooltip.appendChild(item);
  });
  tooltip.hidden=false;
  const wrapRect=chartWrap.getBoundingClientRect();
  const left=clientX-wrapRect.left+14;
  const top=clientY-wrapRect.top+12;
  const maxLeft=Math.max(6,chartWrap.clientWidth-tooltip.offsetWidth-6);
  tooltip.style.left=`${Math.min(Math.max(6,left),maxLeft)}px`;
  tooltip.style.top=`${Math.min(Math.max(6,top),Math.max(6,chartWrap.clientHeight-tooltip.offsetHeight-6))}px`;
  svg.setAttribute("aria-label",`${date} 数据提示已显示`);
}
function handlePointer(event) {
  if(!currentPlot||!currentPlot.dates.length) return;
  const rect=svg.getBoundingClientRect();
  const svgX=(event.clientX-rect.left)/rect.width*currentPlot.W;
  if(svgX<currentPlot.L||svgX>currentPlot.W-currentPlot.R) return;
  const target=currentPlot.startMs+(svgX-currentPlot.L)/currentPlot.PW*(currentPlot.endMs-currentPlot.startMs);
  showTooltip(nearestDate(currentPlot.dates,target),event.clientX,event.clientY);
}
svg.addEventListener("pointermove",handlePointer);
svg.addEventListener("pointerdown",handlePointer);
svg.addEventListener("pointerleave",()=>{
  if(currentPlot) {
    currentPlot.crosshair.setAttribute("visibility","hidden");
    currentPlot.markByCode.forEach(mark=>mark.setAttribute("visibility","hidden"));
  }
  tooltip.hidden=true;
});
svg.addEventListener("keydown",event=>{
  if(!currentPlot||!currentPlot.dates.length||!["ArrowLeft","ArrowRight"].includes(event.key)) return;
  event.preventDefault();
  const active=tooltip.hidden?-1:currentPlot.dates.indexOf(tooltip.querySelector(".tooltip-date")?.textContent);
  const next=Math.max(0,Math.min(currentPlot.dates.length-1,active+(event.key==="ArrowRight"?1:-1)));
  const rect=svg.getBoundingClientRect();
  const date=currentPlot.dates[next];
  const screenX=rect.left+currentPlot.x(date)/currentPlot.W*rect.width;
  showTooltip(date,screenX,rect.top+rect.height/2);
});
document.querySelectorAll("[data-range]").forEach(button=>button.addEventListener("click",()=>{
  range=button.dataset.range==="all"?"all":Number(button.dataset.range);
  document.querySelectorAll("[data-range]").forEach(b=>b.setAttribute("aria-pressed",String(b===button)));
  draw();
}));
showTracks.addEventListener("change",draw);
trackWindow.addEventListener("change",draw);
const routes=DATA.series.map(item=>`${item.code} ${item.priceProvider}/${item.priceEndpoint}`).join("；");
document.getElementById("method").textContent=`六支 ETF 使用截至 ${DATA.asOf} 的未复权日收盘价；每支序列固定以完整数据中首个有效收盘价归一化为 100，切换观察窗口不重置基准。行情路由：${routes}。`;
document.getElementById("build-info").textContent=`快照 ${DATA.asOf} · 页面生成 ${DATA.builtAt}`;
makeCards();
draw();
</script>
</body>
</html>"""
    return page.replace("__DATA__", serialized).replace("__ASOF__", payload["asOf"])


def main() -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(render(load_data()), encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
