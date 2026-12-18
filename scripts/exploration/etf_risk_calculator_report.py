"""Build the offline ETF Risk Calculator page from admitted adjusted assets."""
from __future__ import annotations

from collections import Counter
from datetime import datetime
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research.etf_risk_calculator import (  # noqa: E402
    WATCHLIST_STATE,
    calculate_etfs,
    calculate_etf,
)
from src.market_facts.etf_adjusted import check_coverage  # noqa: E402
from src.market_facts.etf_adjusted.identity import CANDIDATE_ROOT  # noqa: E402

OUTPUT = ROOT / "data/audits/etf_risk_calculator/etf_risk_calculator.html"
RECEIPT_NAME = "etf_risk_calculator_update_receipt.json"
DEFAULT_WINDOW = "2y"
WINDOWS = (
    {"id": "1y", "label": "近1年", "lookback_years": 1},
    {"id": "2y", "label": "近2年", "lookback_years": 2},
    {"id": "listing", "label": "全部可用历史", "lookback_years": None},
)


def _latest_manifest_path(root: Path) -> Path:
    pointer = root / WATCHLIST_STATE / "latest"
    if not pointer.is_symlink():
        raise ValueError(f"latest ETF adjusted asset pointer missing: {pointer}")
    versions = (root / WATCHLIST_STATE / "versions").resolve()
    version_dir = pointer.resolve()
    if version_dir.parent != versions or not version_dir.is_dir():
        raise ValueError("latest ETF adjusted asset pointer escapes versions directory")
    manifest = version_dir / "asset" / "manifest.json"
    if not manifest.is_file():
        raise ValueError(f"latest asset manifest missing: {manifest}")
    return manifest


def _compact_record(result):
    item = result.get("asset_provenance", {})
    return {
        "code": result["symbol"],
        "name": item.get("etf_name") or result["symbol"],
        "provider": item.get("provider_symbol"),
        "assetAdmissionKind": item.get("asset_admission_kind"),
        "assetAdmissionStatus": item.get("asset_admission_status"),
        "assetManifest": item.get("asset_manifest"),
        "assetManifestSha256": item.get("asset_manifest_sha256"),
        "calculation": result["calculation_status"],
        "quality": result["data_quality_status"],
        "qualityFlags": result["data_quality_flags"],
        "warnings": result["warnings"],
        "undefined": result["undefined_metrics"],
        "windowStart": result["window_start"],
        "windowEnd": result["window_end"],
        "effectiveStart": result["effective_window_start"],
        "effectiveEnd": result["effective_window_end"],
        "n": result["n_observations"],
        "metrics": result["metrics"],
        "details": result["details"],
    }


def build_payload(root: Path = ROOT, *, now: datetime | None = None) -> dict:
    root = Path(root)
    manifest_path = _latest_manifest_path(root)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    codes = sorted(item["symbol"] for item in manifest.get("instruments", []))
    if not codes:
        raise ValueError("latest asset manifest has no instruments")

    candidate_paths_by_code: dict[str, list[Path]] = {}
    for path in sorted((root / CANDIDATE_ROOT).glob("*/*/manifest.json")):
        code = path.parent.name
        if code.isdigit() and len(code) == 6 and code in set(codes):
            candidate_paths_by_code.setdefault(code, []).append(path)
    candidate_manifests = {}
    candidate_decisions = []
    for code in sorted(candidate_paths_by_code):
        coverage = check_coverage(code, root=root)
        item = coverage["results"][0]
        source = item.get("source") or {}
        selected = (
            bool(item.get("covered"))
            and source.get("kind") == "accepted_full_history_candidate"
            and source.get("published") is False
        )
        if selected:
            candidate_manifests[code] = root / source["manifest"]
        candidate_decisions.append({
            "code": code,
            "candidateManifests": [
                path.relative_to(root).as_posix()
                for path in candidate_paths_by_code[code]
            ],
            "selected": selected,
            "covered": bool(item.get("covered")),
            "coverageStatus": item.get("status"),
            "coverageAction": item.get("action"),
            "selectedSourceKind": source.get("kind"),
            "selectedSourceManifest": source.get("manifest"),
            "issues": list(item.get("issues") or []),
        })

    windows = []
    reference = None
    for window in WINDOWS:
        results = calculate_etfs(
            None,
            root=root,
            lookback_years=window["lookback_years"],
        )
        results_by_code = {result["symbol"]: result for result in results}
        for code, candidate_manifest in candidate_manifests.items():
            results_by_code[code] = calculate_etf(
                code,
                root=root,
                asset_manifest=candidate_manifest,
                lookback_years=window["lookback_years"],
            )
        results = list(results_by_code.values())
        if sorted(result["symbol"] for result in results) != codes:
            raise ValueError(f"{window['id']}: calculated symbol set does not match asset")
        results = sorted(results, key=lambda result: result["symbol"])
        if reference is None:
            reference = results[0]
        windows.append({
            "id": window["id"],
            "label": window["label"],
            "lookbackYears": window["lookback_years"],
            "etfs": [_compact_record(result) for result in results],
        })

    provenance = reference.get("asset_provenance", {})
    asset_sources = {
        (
            record.get("assetAdmissionKind"),
            record.get("assetManifest"),
            record.get("assetManifestSha256"),
        )
        for record in windows[0]["etfs"]
    }
    mixed_sources = len(asset_sources) > 1
    source_summary = [
        {
            "admissionKind": kind,
            "manifest": path,
            "manifestSha256": digest,
        }
        for kind, path, digest in sorted(
            asset_sources, key=lambda source: (source[0] or "", source[1] or "")
        )
    ]
    generated_at = (now.astimezone() if now is not None else datetime.now().astimezone())
    return {
        "profileVersion": reference["profile_version"],
        "operatorVersion": reference["algorithm_version"],
        "calculatorVersion": provenance.get("calculator_version"),
        "hplrHorizonDays": reference["holding_period_trading_days"],
        "defaultWindow": DEFAULT_WINDOW,
        "candidateAssetCount": sum(
            record.get("assetAdmissionKind") == "candidate"
            for record in next(
                window for window in windows if window["id"] == DEFAULT_WINDOW
            )["etfs"]
        ),
        "windows": windows,
        "asOf": provenance.get("asset_trade_date") or reference["as_of"],
        "generatedAt": generated_at.strftime("%Y-%m-%d %H:%M %Z"),
        "generatedAtIso": generated_at.isoformat(timespec="seconds"),
        "assetReleaseVersion": (
            "mixed" if mixed_sources else provenance.get("asset_release_version")
        ),
        "assetManifestSha256": (
            None if mixed_sources else provenance.get("asset_manifest_sha256")
        ),
        "assetManifest": None if mixed_sources else provenance.get("asset_manifest"),
        "assetSources": source_summary,
        "priceBasis": reference["price_basis"],
        "adjustmentMethod": reference["adjustment_method"],
        "source": reference["source"],
        "sourceEndpoint": reference["source_endpoint"],
        "candidateDecisions": candidate_decisions,
    }


def render(payload: dict) -> str:
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    as_of = payload["asOf"]
    generated_at = payload["generatedAt"]
    default_window = next(
        window for window in payload["windows"] if window["id"] == payload["defaultWindow"]
    )
    count = len(default_window["etfs"])
    horizon = payload["hplrHorizonDays"]
    window_buttons = "".join(
        f'<button type="button" data-window="{window["id"]}" '
        f'aria-pressed="{"true" if window["id"] == payload["defaultWindow"] else "false"}">'
        f'{window["label"]}</button>'
        for window in payload["windows"]
    )
    page = r'''<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light">
  <meta name="data-date" content="__AS_OF__">
  <title>ETF 风险计算器 · __AS_OF__</title>
  <style>
    :root { color-scheme: light; --blue:#174A7C; --deep:#06213D; --cyan:#7ECDEB; --light-blue:#DDEFF8; --cream:#FFF9EF; --gold:#D79A36; --text:#1F2D3D; --muted:#6B7C8F; --line:#E4EDF2; --card:#FFFFFF; }
    * { box-sizing: border-box; }
    body { margin:0; color:var(--text); background:linear-gradient(150deg,#F3F9FC 0%,var(--cream) 86%); font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB",sans-serif; }
    .page { width:min(1160px,calc(100% - 36px)); margin:0 auto; padding:38px 0 32px; }
    header { display:flex; justify-content:space-between; align-items:flex-start; gap:22px; margin-bottom:22px; }
    .eyebrow { color:var(--blue); font-size:12px; font-weight:780; letter-spacing:.12em; text-transform:uppercase; }
    h1 { margin:8px 0 8px; color:var(--deep); font-size:clamp(30px,5vw,44px); line-height:1.08; letter-spacing:-.04em; }
    .intro { max-width:780px; margin:0; color:var(--muted); font-size:14px; line-height:1.75; }
    .brand { flex:none; display:grid; place-items:center; width:46px; height:46px; border:1px solid #C8DFEB; border-radius:15px 12px 16px 11px; background:#FFF; color:var(--blue); font-size:13px; font-weight:800; box-shadow:2px 3px 0 var(--light-blue); transform:rotate(-3deg); }
    .summary { display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin:0 0 18px; color:var(--muted); font-size:12px; }
    .summary strong { color:var(--blue); font-size:16px; }
    .dot { width:5px; height:5px; border-radius:50%; background:var(--gold); }
    .card { border:1px solid var(--line); border-radius:17px; background:var(--card); box-shadow:0 12px 30px #174A7C0D; }
    .search-card { padding:18px 20px; }
    .window-row { display:flex; align-items:center; flex-wrap:wrap; gap:10px; padding-bottom:14px; margin-bottom:14px; border-bottom:1px solid #EDF2F4; }
    .window-label { color:var(--blue); font-size:11px; font-weight:760; letter-spacing:.06em; }
    .window-toggle { display:inline-flex; gap:2px; padding:3px; border:1px solid #D7E6ED; border-radius:11px; background:#F4FAFD; }
    .window-toggle button { border:0; border-radius:8px; padding:7px 14px; background:transparent; color:var(--blue); font:inherit; font-size:12px; font-weight:720; cursor:pointer; transition:background .15s ease, color .15s ease; }
    .window-toggle button[aria-pressed="true"] { background:var(--blue); color:#FFF; }
    .window-toggle button:focus-visible { outline:3px solid var(--cyan); outline-offset:2px; }
    .window-hint { flex:1 1 280px; color:var(--muted); font-size:11px; line-height:1.6; }
    .search-row { display:flex; gap:10px; align-items:stretch; flex-wrap:wrap; }
    .input-wrap { position:relative; flex:1 1 280px; }
    .input-label { display:block; margin:0 0 7px; color:var(--blue); font-size:11px; font-weight:750; letter-spacing:.06em; }
    input[type="text"], input[type="search"], select { width:100%; min-height:44px; border:1px solid #D4E2E9; border-radius:10px; background:#FFF; color:var(--text); font:inherit; font-size:14px; padding:0 13px; outline:none; }
    input[type="text"]:focus, input[type="search"]:focus, select:focus { border-color:var(--cyan); box-shadow:0 0 0 3px #7ECDEB33; }
    .search-btn { align-self:flex-end; min-height:44px; padding:0 18px; border:0; border-radius:10px; background:var(--blue); color:#FFF; font:inherit; font-size:13px; font-weight:750; cursor:pointer; transition:background .15s ease; }
    .search-btn:hover { background:var(--deep); }
    .search-btn:focus-visible, .row-btn:focus-visible { outline:3px solid var(--cyan); outline-offset:3px; }
    .quick { display:flex; align-items:center; flex-wrap:wrap; gap:7px; margin-top:12px; color:var(--muted); font-size:11px; }
    .quick button { border:1px solid #D7E6ED; border-radius:99px; background:#F9FCFD; color:var(--blue); padding:5px 10px; font:inherit; font-size:11px; font-weight:650; cursor:pointer; }
    .quick button:hover { border-color:var(--cyan); background:#EDF7FB; }
    .error-box { margin-top:14px; padding:10px 12px; border-radius:10px; background:#FFF3E5; border:1px solid #F0DFC2; color:#8A5B20; font-size:12px; line-height:1.6; }
    .result-card { margin-top:18px; padding:20px 20px 18px; }
    .result-head { display:flex; justify-content:space-between; align-items:flex-start; gap:12px; flex-wrap:wrap; padding-bottom:14px; border-bottom:1px solid #EDF2F4; }
    .result-title { margin:0; color:var(--deep); font-size:25px; letter-spacing:-.02em; }
    .result-title small { color:var(--blue); font-size:13px; font-weight:650; letter-spacing:0; margin-left:8px; }
    .result-meta { margin:7px 0 0; color:var(--muted); font-size:12px; line-height:1.7; }
    .badges { display:flex; flex-wrap:wrap; gap:6px; justify-content:flex-end; }
    .pill { display:inline-flex; align-items:center; border-radius:99px; padding:4px 9px; font-size:10px; font-weight:700; letter-spacing:.01em; white-space:nowrap; }
    .pill.full { background:#EAF5EE; color:#32704C; }
    .pill.partial { background:#EAF3F8; color:#245B7A; }
    .pill.warn { background:#FFF3E5; color:#8A5B20; }
    .pill.bad { background:#FBECEC; color:#963B36; }
    .pill.neutral { background:#F1F3F5; color:#7A8792; }
    .pill.gold { background:#FFF7E8; color:#8B5D16; }
    .metric-grid { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:12px; margin-top:16px; }
    .metric { min-height:176px; padding:14px 14px 13px; border:1px solid #E0EBF0; border-radius:14px; background:linear-gradient(180deg,#FBFDFE,#FFF); display:flex; flex-direction:column; }
    .metric.top { border-color:#E9D6AE; background:linear-gradient(180deg,#FFFCF5,#FFF); }
    .metric-head { display:flex; align-items:center; justify-content:space-between; gap:6px; color:var(--blue); font-size:11px; font-weight:760; }
    .metric-code { display:inline-grid; place-items:center; min-width:30px; height:21px; border-radius:6px; background:var(--light-blue); color:var(--blue); font-size:10px; letter-spacing:.03em; }
    .metric.top .metric-code { background:#FBEBCF; color:#7A4A24; }
    .metric-abbr { color:var(--muted); font-weight:650; font-size:10px; letter-spacing:.04em; }
    .metric-dim { margin-top:10px; color:var(--blue); font-size:10px; font-weight:760; letter-spacing:.06em; }
    .metric.top .metric-dim { color:#9A6214; }
    .metric h3 { margin:4px 0 4px; color:var(--deep); font-size:15px; }
    .metric-value { margin-top:4px; color:var(--blue); font-size:29px; font-weight:780; letter-spacing:-.04em; line-height:1.15; }
    .metric.top .metric-value { color:#9A6214; }
    .metric-sub { margin-top:auto; padding-top:9px; color:var(--muted); font-size:11px; line-height:1.55; }
    .result-detail { margin-top:14px; display:grid; grid-template-columns:1.3fr 1fr; gap:12px; }
    .detail-box { padding:12px 14px; border:1px solid #E7EFF3; border-radius:12px; background:#FCFDFE; color:var(--muted); font-size:11px; line-height:1.7; }
    .detail-box strong { color:var(--text); font-weight:680; }
    .detail-box h4 { margin:0 0 5px; color:var(--blue); font-size:11px; letter-spacing:.03em; }
    .notes { margin-top:12px; padding:11px 14px; border:1px solid #E7EFF3; border-radius:12px; background:#FFF; color:var(--muted); font-size:11px; line-height:1.7; }
    .notes summary { cursor:pointer; color:var(--blue); font-weight:720; font-size:11px; }
    .notes p { margin:8px 0 0; }
    .section-head { display:flex; justify-content:space-between; align-items:flex-end; flex-wrap:wrap; gap:12px; margin:26px 2px 11px; }
    .section-head h2 { margin:0; color:var(--deep); font-size:20px; letter-spacing:-.02em; }
    .section-head p { margin:4px 0 0; color:var(--muted); font-size:11px; line-height:1.6; }
    .table-controls { display:flex; gap:9px; align-items:center; flex-wrap:wrap; }
    .table-controls input[type="search"] { width:190px; min-height:36px; font-size:12px; padding:0 10px; }
    .table-controls select { width:170px; min-height:36px; font-size:12px; padding:0 8px; }
    .table-card { overflow:hidden; }
    .table-scroll { max-height:560px; overflow:auto; }
    table { width:100%; border-collapse:collapse; font-size:12px; }
    th, td { padding:9px 10px; border-bottom:1px solid #EDF2F4; text-align:left; white-space:nowrap; }
    th { position:sticky; top:0; z-index:1; background:#F4FAFD; color:var(--blue); font-size:10px; font-weight:760; cursor:pointer; user-select:none; }
    th:hover { background:#EAF5FA; }
    td.num, th.num { text-align:right; font-variant-numeric:tabular-nums; }
    tbody tr { cursor:pointer; }
    tbody tr:hover { background:#F6FBFD; }
    tbody tr.selected { background:#FFF9EC; }
    .code-cell { color:var(--blue); font-weight:760; }
    .name-cell { max-width:230px; overflow:hidden; text-overflow:ellipsis; }
    .muted-cell { color:var(--muted); }
    .table-foot { display:flex; justify-content:space-between; gap:10px; flex-wrap:wrap; padding:10px 14px; color:var(--muted); font-size:11px; background:#FCFDFE; }
    .legend-grid { display:grid; grid-template-columns:repeat(5,minmax(0,1fr)); gap:10px; margin-top:10px; }
    .legend-item { padding:10px 12px; border:1px solid #E7EFF3; border-radius:10px; background:#FCFDFE; color:var(--muted); font-size:11px; line-height:1.65; }
    .legend-item strong { display:block; margin-bottom:4px; }
    footer { display:flex; justify-content:space-between; gap:16px; flex-wrap:wrap; margin-top:24px; padding-top:14px; border-top:1px solid #DDE8ED; color:var(--muted); font-size:11px; line-height:1.7; }
    .disclaimer { margin-top:16px; padding:12px 15px; border:1px solid #EADBBF; border-radius:12px; background:var(--cream); color:#755629; font-size:11px; line-height:1.75; }
    @media (max-width: 980px) { .metric-grid { grid-template-columns:repeat(2,minmax(0,1fr)); } .result-detail { grid-template-columns:1fr; } .legend-grid { grid-template-columns:repeat(2,minmax(0,1fr)); } }
    @media (max-width: 640px) { .page { width:min(100% - 24px,560px); padding-top:26px; } .metric-grid { grid-template-columns:1fr; } .metric { min-height:auto; } header { margin-bottom:18px; } .badges { justify-content:flex-start; } }
  </style>
</head>
<body>
  <main class="page">
    <header>
      <div>
        <div class="eyebrow">AKsignal · Local tools</div>
        <h1>ETF 风险计算器</h1>
        <p class="intro">输入六位 ETF 代码，查看已验收复权收盘资产下的 __PROFILE__ 四项核心风险指标。若 check_coverage 选择已验收隔离候选则使用候选，其余使用正式 latest；来源会按 ETF 标明。</p>
      </div>
      <div class="brand" aria-label="ZH mark">ZH</div>
    </header>
    <p class="summary"><strong>__COUNT__</strong> 只 ETF <span class="dot"></span> 全历史候选覆盖 <strong>__CANDIDATE_COUNT__</strong> 只 <span class="dot"></span> 数据截至 <strong>__AS_OF__</strong> <span class="dot"></span> 支持近1年 / 近2年（默认）/ 全部可用历史 <span class="dot"></span> HPLR 固定 40 交易日 <span class="dot"></span> 离线静态快照</p>

    <section class="card search-card" aria-label="ETF 代码与统计窗口查询">
      <div class="window-row">
        <span class="window-label">统计窗口</span>
        <div class="window-toggle" id="window-toggle" role="group" aria-label="统计窗口">__WINDOW_BUTTONS__</div>
        <span class="window-hint" id="window-hint"></span>
      </div>
      <form id="risk-form" autocomplete="off">
        <div class="search-row">
          <div class="input-wrap">
            <label class="input-label" for="code-input">ETF 代码（六位数字，可带 .SH / .SZ）</label>
            <input id="code-input" name="code" type="text" list="etf-options" placeholder="例如 510300、588000、159915" inputmode="text" spellcheck="false" aria-describedby="code-help">
            <datalist id="etf-options"></datalist>
          </div>
          <button class="search-btn" type="submit">计算风险画像</button>
        </div>
        <div class="quick" id="code-help"><span>试试：</span><button type="button" data-code="510300">510300 300ETF</button><button type="button" data-code="588000">588000 科创50</button><button type="button" data-code="159915">159915 创业板ETF</button><button type="button" data-code="512890">512890 红利低波ETF</button></div>
        <div id="error-box" class="error-box" hidden></div>
      </form>
    </section>

    <section class="card result-card" id="result-card" aria-live="polite"></section>

    <div class="section-head">
      <div>
        <h2>全部样本</h2>
        <p id="table-heading">点击任意一行可查看该 ETF 的完整风险画像；切换统计窗口会同步更新指标与排序。</p>
      </div>
      <div class="table-controls">
        <input id="table-search" type="search" placeholder="筛选代码或名称" aria-label="筛选代码或名称">
        <select id="table-sort" aria-label="排序方式">
          <option value="mdd">最大回撤从高到低</option>
          <option value="ddr">下跌日占比从高到低</option>
          <option value="duration">最长回撤从高到低</option>
          <option value="hplr">持有亏损率从高到低</option>
          <option value="code">代码升序</option>
          <option value="name">名称升序</option>
        </select>
      </div>
    </div>
    <section class="card table-card" aria-label="全部 ETF 风险指标">
      <div class="table-scroll">
        <table>
          <thead>
            <tr>
              <th data-sort="code">代码</th>
              <th data-sort="name">简称</th>
              <th>数据资产</th>
              <th class="num" data-sort="mdd">最大回撤 MDD</th>
              <th class="num" data-sort="ddr">下跌日占比 DDR</th>
              <th class="num" data-sort="duration" title="Longest Drawdown Duration">最长回撤 LDD</th>
              <th class="num" data-sort="hplr">持有亏损率 HPLR-40D</th>
              <th>数据覆盖状态</th>
            </tr>
          </thead>
          <tbody id="risk-table-body"></tbody>
        </table>
      </div>
      <div class="table-foot"><span id="table-count"></span><span>四项核心风险指标：MDD 幅度、DDR 频率、LDD（Longest Drawdown Duration）时间、HPLR-40D 持有亏损频率；比率展示为百分数，时长单位为交易日，— 表示未定义。</span></div>
    </section>

    <details class="notes" aria-label="数据覆盖状态说明">
      <summary>数据覆盖状态说明（完整覆盖 / 上市不足 / 历史受限 / 行情缺失 / 尚未核验）</summary>
      <div class="legend-grid">
        <div class="legend-item"><strong><span class="pill full">完整覆盖</span></strong>所选时间范围内的应有交易日行情全部齐备。</div>
        <div class="legend-item"><strong><span class="pill partial">上市不足</span></strong>基金上市时间晚于所选窗口起点，但上市后的行情完整。</div>
        <div class="legend-item"><strong><span class="pill warn">历史受限</span></strong>基金实际上市时间更早，但现有数据资产未覆盖全部历史。</div>
        <div class="legend-item"><strong><span class="pill warn">行情缺失</span></strong>应有行情的交易日存在数据缺失，可能影响指标准确性。</div>
        <div class="legend-item"><strong><span class="pill neutral">尚未核验</span></strong>数据完整性、交易日历或复权信息尚无法确认。</div>
      </div>
    </details>

    <div class="disclaimer">指标为历史样本描述，不预测未来收益、不构成投资建议或交易动作。数据来自 AKsignal 已验收复权收盘资产（adjusted_etf_close / qfq）；对本地候选目录内代码以 check_coverage 的已验收来源选择为准，仅在选中隔离候选时使用候选资产，其余使用正式 latest；未联网采集、未发布或修改正式指针。四项核心风险分别观察：幅度——MDD 为历史收盘价最大回撤幅度；频率——DDR 为严格下跌交易日占比；时间——LDD（Longest Drawdown Duration，最长回撤持续时间）为所有回撤事件中持续时间最长的一次峰值至恢复交易日间隔（期末未恢复为右删失下限）；持有亏损频率——HPLR-40D 为滚动持有 __HOLDING__ 个交易日（并持有至期末卖出）后亏损窗口占比。统计窗口可选近1年、近2年（默认）或全部可用历史；「全部可用历史」使用所选资产所能提供的最长历史，实际基金上市时间早于资产采集起点的 ETF 会显式标记为“历史受限”。不同 ETF 的上市与可用历史不同，结果不含费用、税费、滑点或流动性影响。</div>
    <footer><span>本地静态页 · 不上传数据 · 指标 __PROFILE__ · 资产版本 __RELEASE__</span><span>生成时间 __GENERATED__</span></footer>
  </main>
  <script id="risk-data" type="application/json">__PAYLOAD__</script>
  <script>
    const DATA = JSON.parse(document.getElementById('risk-data').textContent);
    const windowById = new Map(DATA.windows.map(item => [item.id, item]));
    const input = document.getElementById('code-input');
    const form = document.getElementById('risk-form');
    const errorBox = document.getElementById('error-box');
    const resultCard = document.getElementById('result-card');
    const tableBody = document.getElementById('risk-table-body');
    const tableSearch = document.getElementById('table-search');
    const tableSort = document.getElementById('table-sort');
    const tableCount = document.getElementById('table-count');
    const tableHeading = document.getElementById('table-heading');
    const windowHint = document.getElementById('window-hint');
    const options = document.getElementById('etf-options');
    const windowButtons = document.querySelectorAll('#window-toggle button');
    let currentWindowId = DATA.defaultWindow || '2y';
    let currentWindow = windowById.get(currentWindowId);
    let byCode = new Map(currentWindow.etfs.map(item => [item.code, item]));
    let selectedCode = null;
    let sortKey = tableSort.value;

    const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
    const pct = (value, digits = 2) => value == null ? '—' : (value * 100).toFixed(digits) + '%';
    const integer = value => value == null ? '—' : String(value);
    const valueOrDash = value => value == null || value === '' ? '—' : value;

    function windowLabel(window) {
      return window.lookbackYears == null ? '全部可用历史' : `近${window.lookbackYears}年`;
    }
    function windowHintText(window) {
      if (window.lookbackYears == null) {
        return '全部可用历史：使用当前复权资产所能提供的最长历史；实际基金上市时间早于资产采集起点的相关 ETF，数据覆盖状态会标记为“历史受限”并展示实际有效窗口。';
      }
      return `${windowLabel(window)}：名义窗口为最近 ${window.lookbackYears} 个自然年；R05 固定为 HPLR-40D（${DATA.hplrHorizonDays} 个交易日滚动持有）。`;
    }
    const QUALITY_STATUS = {
      FULL: {name: '完整覆盖', desc: '所选时间范围内的应有交易日行情全部齐备。'},
      PARTIAL: {name: '上市不足', desc: '基金上市时间晚于所选窗口起点，但上市后的行情完整。'},
      TRUNCATED: {name: '历史受限', desc: '基金实际上市时间更早，但现有数据资产未覆盖全部历史。'},
      GAPPED: {name: '行情缺失', desc: '应有行情的交易日存在数据缺失，可能影响指标准确性。'},
      UNVERIFIED: {name: '尚未核验', desc: '数据完整性、交易日历或复权信息尚无法确认。'}
    };
    const QUALITY_FLAG_LABELS = {
      POINT_IN_TIME_UNVERIFIED: '时点来源未核验',
      SHORTER_HISTORY_CONFIRMED_BY_LISTING_DATE: '已核验上市日导致历史较短',
      SOURCE_TRUNCATED: '采集起点晚于应有历史起点',
      MISSING_EXPECTED_SESSIONS: '存在应有交易日行情缺失',
      HISTORY_START_UNVERIFIED: '历史起点未核验',
      HISTORY_START_NOT_EXPLAINED_BY_LISTING: '窗口起点缺失且无法由上市日解释',
      MISSING_HISTORY_AT_WINDOW_START: '窗口起点历史缺失',
      CALENDAR_COVERAGE_UNVERIFIED: '交易日历覆盖未核验',
      ADJUSTMENT_METHOD_UNDECLARED: '复权方式未声明',
      SOURCE_UNDECLARED: '行情来源未声明',
      LATEST_OBSERVATION_BEFORE_TARGET: '最新观察日早于目标日'
    };
    const METRIC_LABELS = {
      max_drawdown: '最大回撤幅度 MDD',
      down_day_ratio: '下跌交易日占比 DDR',
      longest_drawdown_duration_trading_days: '最长回撤持续时间 Longest Drawdown Duration（LDD）',
      rolling_holding_loss_ratio: '滚动持有亏损率 HPLR-40D'
    };
    const WARNING_LABELS = {
      'point-in-time provenance not verified': '时点来源未核验',
      'history window shortened by declared listing date': '历史窗口因已核验的上市日而缩短',
      'full-window trading-calendar coverage not verified': '完整窗口交易日历覆盖未核验',
      'source collection began after the required history start': '行情采集起点晚于所需历史起点',
      'declared listing date is unverified and not used for coverage': '声明的上市日期未核验，不用于覆盖判断',
      'trading calendar not supplied; coverage unverified': '未提供交易日历，覆盖情况未核验',
      'requested date mapped to previous calendar session': '请求日映射至此前最近交易日',
      'at least two valid closes are required': '至少需要两个有效收盘价',
      'history start is data-defined; declare source_window_start or a verified listing_date': '历史起点由数据本身决定，未声明采集起点或已核验上市日'
    };
    function qualityInfo(status) {
      return QUALITY_STATUS[status] || {name: status || '尚未核验', desc: '状态说明缺失。'};
    }
    function qualityClass(status) {
      if (status === 'FULL') return 'full';
      if (status === 'PARTIAL') return 'partial';
      if (status === 'TRUNCATED' || status === 'GAPPED') return 'warn';
      if (status === 'UNVERIFIED') return 'neutral';
      return 'bad';
    }
    function assetSourceLabel(kind) {
      return kind === 'candidate' ? '已验收隔离候选'
        : kind === 'published' ? '正式 latest' : '已验收资产';
    }
    function translateFlag(flag) {
      return QUALITY_FLAG_LABELS[flag] || flag;
    }
    function translateWarning(message) {
      if (WARNING_LABELS[message]) return WARNING_LABELS[message];
      const match = String(message).match(/^insufficient observations for HPLR-40D \((\d+) trading days\)$/);
      if (match) return `有效交易日不足 ${Number(match[1]) + 1} 个，HPLR-40D 未定义`;
      return message;
    }
    function calculationClass(status) {
      return status === 'OK' ? 'full' : status === 'INSUFFICIENT_HISTORY' ? 'warn' : 'bad';
    }
    function normalizeCode(raw) {
      const text = String(raw || '').trim().toUpperCase();
      const match = text.match(/^(\d{6})(?:\.(SH|SZ))?$/);
      if (!match) return {error: '请输入六位 ETF 代码，例如 510300 或 510300.SH。'};
      return {code: match[1], suffix: match[2] || null};
    }
    function findRecord(raw) {
      const parsed = normalizeCode(raw);
      if (parsed.error) return {error: parsed.error};
      const record = byCode.get(parsed.code);
      if (!record) return {error: `未找到 ${parsed.code}：当前快照覆盖 ${currentWindow.etfs.length} 只观察池 ETF，请在下方列表中筛选或核对代码。`};
      if (parsed.suffix && record.provider && !record.provider.endsWith('.' + parsed.suffix)) {
        return {error: `代码后缀与登记市场不一致：${record.code} 对应 ${record.provider}。`};
      }
      return {record};
    }
    function metricCard({code, dimension, name, abbr, value, sub, top}) {
      return `<article class="metric${top ? ' top' : ''}">
        <div class="metric-head"><span class="metric-code">${code}</span><span class="metric-abbr">${abbr}</span></div>
        <div class="metric-dim">${dimension}</div>
        <h3>${name}</h3>
        <div class="metric-value">${value}</div>
        <div class="metric-sub">${sub}</div>
      </article>`;
    }
    function renderRecord(record) {
      const m = record.metrics || {};
      const d = record.details || {};
      const mddSub = m.max_drawdown == null ? '历史不足，未定义'
        : (m.max_drawdown === 0 ? '窗口内未出现回撤' : `峰值 ${valueOrDash(d.max_drawdown_peak_date)} → 谷底 ${valueOrDash(d.max_drawdown_trough_date)}`);
      const durationSub = m.longest_drawdown_duration_trading_days == null ? '历史不足，未定义'
        : d.longest_drawdown_ongoing
          ? `${valueOrDash(d.longest_drawdown_peak_date)} 起，期末尚未恢复（右删失）`
          : d.longest_drawdown_peak_date
            ? `${d.longest_drawdown_peak_date} → ${d.longest_drawdown_recovery_date} · 自然日 ${d.longest_drawdown_duration_calendar_days} 天`
            : '窗口内无回撤事件';
      const hplrSub = m.rolling_holding_loss_ratio == null
        ? `历史不足 ${DATA.hplrHorizonDays + 1} 个交易日`
        : `${integer(d.loss_window_count)} / ${integer(d.holding_window_count)} 个滚动 ${DATA.hplrHorizonDays} 日窗口亏损`;
      const cards = [
        metricCard({code:'R01', dimension:'风险幅度', name:'最大回撤幅度', abbr:'MDD', value:pct(m.max_drawdown), sub:mddSub, top:true}),
        metricCard({code:'R04', dimension:'风险频率', name:'下跌交易日占比', abbr:'DDR', value:pct(m.down_day_ratio), sub:`${integer(d.down_observations)} / ${integer(d.return_observations)} 个下跌交易日`}),
        metricCard({code:'R03', dimension:'风险时间', name:'最长回撤持续时间', abbr:'LDD', value:m.longest_drawdown_duration_trading_days == null ? '—' : `${m.longest_drawdown_duration_trading_days} 日`, sub:durationSub}),
        metricCard({code:'R05', dimension:'持有风险', name:'滚动持有亏损率（40D）', abbr:'HPLR-40D', value:pct(m.rolling_holding_loss_ratio), sub:hplrSub})
      ].join('');
      const quality = qualityInfo(record.quality);
      const flags = (record.qualityFlags || []).map(flag => `<span class="pill neutral" title="${escapeHtml(flag)}">${escapeHtml(translateFlag(flag))}</span>`).join('');
      const warnings = (record.warnings || []).map(message => escapeHtml(translateWarning(message))).join('；');
      const undefinedMetrics = (record.undefined || []).length
        ? record.undefined.map(name => METRIC_LABELS[name] || name).join('、')
        : '无';
      resultCard.innerHTML = `
        <div class="result-head">
          <div>
            <h2 class="result-title">${escapeHtml(record.name)}<small>${escapeHtml(record.code)} · ${escapeHtml(record.provider || '')}</small></h2>
            <p class="result-meta">${escapeHtml(windowLabel(currentWindow))} · 有效窗口 ${valueOrDash(record.effectiveStart)} ~ ${valueOrDash(record.effectiveEnd)} · ${integer(record.n)} 个交易日 · ${escapeHtml(DATA.priceBasis)} / ${escapeHtml(DATA.adjustmentMethod)} · ${escapeHtml(assetSourceLabel(record.assetAdmissionKind))}</p>
          </div>
          <div class="badges">
            <span class="pill partial">统计窗口 ${escapeHtml(windowLabel(currentWindow))}</span>
            <span class="pill ${qualityClass(record.quality)}" title="${escapeHtml(quality.desc)}">数据覆盖状态 ${escapeHtml(quality.name)}</span>
            <span class="pill ${calculationClass(record.calculation)}">计算 ${escapeHtml(record.calculation)}</span>
            ${d.longest_drawdown_ongoing ? '<span class="pill gold">最长回撤未恢复</span>' : ''}
          </div>
        </div>
        <div class="metric-grid">${cards}</div>
        <div class="result-detail">
          <div class="detail-box"><h4>窗口与口径</h4>
            <div><strong>统计窗口</strong> ${escapeHtml(windowLabel(currentWindow))}（名义起点 ${valueOrDash(record.windowStart)}） · <strong>数据截至</strong> ${escapeHtml(DATA.asOf)}</div>
            <div><strong>来源</strong> ${escapeHtml(DATA.source || '—')} / ${escapeHtml(DATA.sourceEndpoint || '—')} · <strong>资产</strong> ${escapeHtml(assetSourceLabel(record.assetAdmissionKind))} · Manifest ${escapeHtml(record.assetManifest || '—')} · SHA-256 ${escapeHtml(record.assetManifestSha256 || '—')}</div>
            <div><strong>指标版本</strong> ${escapeHtml(DATA.profileVersion || '')} · <strong>算子版本</strong> ${escapeHtml(DATA.operatorVersion || '')} · <strong>未定义指标</strong> ${escapeHtml(undefinedMetrics)}</div>
            <div><strong>回撤事件</strong> ${integer(d.drawdown_episode_count)} 次 · <strong>HPLR 持有期</strong> 固定 ${DATA.hplrHorizonDays} 个交易日</div>
          </div>
          <div class="detail-box"><h4>数据覆盖状态</h4>
            <div><span class="pill ${qualityClass(record.quality)}">${escapeHtml(quality.name)}</span> ${escapeHtml(quality.desc)}</div>
            <div style="margin-top:6px"><strong>覆盖标记</strong> ${flags || '<span class="muted-cell">无额外覆盖标记</span>'}</div>
            ${warnings ? `<div style="margin-top:5px"><strong>提示</strong> ${warnings}</div>` : ''}
          </div>
        </div>
        <details class="notes"><summary>查看四项核心风险指标口径说明与限制</summary>
          <p>V1.3 收敛为四个独立风险观察维度：幅度（MDD）× 频率（DDR）× 时间（Duration）× 持有亏损频率（HPLR-40D）。R01 MDD 为窗口内收盘价相对滚动最高收盘价的最大跌幅，非负小数，本页显示为百分数。R04 DDR 为严格下跌交易日占日收益观测的比例，平盘不计入下跌日。R03 Longest Drawdown Duration（LDD，最长回撤持续时间）取所有回撤事件中持续时间最长的一次，从峰值日计到首次恢复到该峰值的交易日，期末未恢复时以窗口末日为右删失下限；它衡量“最长被套多久”，不是 R01 最大回撤事件的持续时间。R05 HPLR-40D 为所有滚动 ${DATA.hplrHorizonDays} 个交易日买入持有窗口中，期末复权收盘价低于期初的窗口占比；持有期固定为 ${DATA.hplrHorizonDays} 个交易日，不提供持有期参数，窗口相互重叠，不是独立概率样本。原 R02 TUW 已移出核心指标体系。</p>
          <p>所有指标基于 AKsignal 最新已验收观察池复权收盘资产，采用 adjusted_etf_close / qfq 口径。统计窗口可切换近1年、近2年（默认）或全部可用历史；「全部可用历史」受资产可用历史起点限制，数据覆盖状态会显式标记为“历史受限”。历史窗口、上市时间、复权方式和数据覆盖状态会改变结果；缺少历史时返回 —，不会补造价格。结果不包含交易成本、税费、滑点、跟踪偏离、折溢价或流动性影响，不构成投资建议。</p>
        </details>`;
      selectedCode = record.code;
      input.value = record.code;
      errorBox.hidden = true;
      renderTable();
    }
    function showError(message) {
      errorBox.textContent = message;
      errorBox.hidden = false;
    }
    function sortRecords(rows) {
      const numberValue = v => v == null ? -Infinity : v;
      const compareName = (a, b) => a.name.localeCompare(b.name, 'zh-CN');
      if (sortKey === 'code') return rows.sort((a, b) => a.code.localeCompare(b.code));
      if (sortKey === 'name') return rows.sort((a, b) => compareName(a, b) || a.code.localeCompare(b.code));
      if (sortKey === 'mdd') return rows.sort((a, b) => numberValue(b.metrics.max_drawdown) - numberValue(a.metrics.max_drawdown) || a.code.localeCompare(b.code));
      if (sortKey === 'ddr') return rows.sort((a, b) => numberValue(b.metrics.down_day_ratio) - numberValue(a.metrics.down_day_ratio) || a.code.localeCompare(b.code));
      if (sortKey === 'duration') return rows.sort((a, b) => numberValue(b.metrics.longest_drawdown_duration_trading_days) - numberValue(a.metrics.longest_drawdown_duration_trading_days) || a.code.localeCompare(b.code));
      return rows.sort((a, b) => numberValue(b.metrics.rolling_holding_loss_ratio) - numberValue(a.metrics.rolling_holding_loss_ratio) || a.code.localeCompare(b.code));
    }
    function renderTable() {
      const query = tableSearch.value.trim().toLowerCase();
      const rows = currentWindow.etfs.filter(item => !query || item.code.toLowerCase().includes(query) || item.name.toLowerCase().includes(query));
      sortRecords(rows);
      tableBody.innerHTML = rows.map(item => {
        const m = item.metrics || {};
        const quality = qualityInfo(item.quality);
        return `<tr data-code="${escapeHtml(item.code)}" class="${item.code === selectedCode ? 'selected' : ''}">
          <td class="code-cell">${escapeHtml(item.code)}</td>
          <td class="name-cell" title="${escapeHtml(item.name)}">${escapeHtml(item.name)}</td>
          <td><span class="pill neutral">${escapeHtml(assetSourceLabel(item.assetAdmissionKind))}</span></td>
          <td class="num">${pct(m.max_drawdown)}</td>
          <td class="num">${pct(m.down_day_ratio)}</td>
          <td class="num">${m.longest_drawdown_duration_trading_days == null ? '—' : m.longest_drawdown_duration_trading_days + ' 日'}</td>
          <td class="num">${pct(m.rolling_holding_loss_ratio)}</td>
          <td><span class="pill ${qualityClass(item.quality)}" title="${escapeHtml(quality.desc)}">${escapeHtml(quality.name)}</span></td>
        </tr>`;
      }).join('');
      tableCount.textContent = `${windowLabel(currentWindow)} · 显示 ${rows.length} / ${currentWindow.etfs.length} 只 ETF`;
      tableHeading.textContent = `当前窗口：${windowLabel(currentWindow)}（点击任意一行查看完整风险画像，切换统计窗口会同步更新指标与排序）`;
    }
    function applyWindow(windowId, keepSelection = true) {
      const next = windowById.get(windowId);
      if (!next) return;
      currentWindowId = windowId;
      currentWindow = next;
      byCode = new Map(currentWindow.etfs.map(item => [item.code, item]));
      windowButtons.forEach(button => {
        button.setAttribute('aria-pressed', button.dataset.window === windowId ? 'true' : 'false');
      });
      windowHint.textContent = windowHintText(currentWindow);
      options.innerHTML = currentWindow.etfs
        .slice()
        .sort((a, b) => a.code.localeCompare(b.code))
        .map(item => `<option value="${item.code}">${item.name}</option>`)
        .join('');
      if (keepSelection) {
        const record = byCode.get(selectedCode) || byCode.get('510300') || currentWindow.etfs[0];
        if (record) renderRecord(record);
      } else {
        renderTable();
      }
    }
    form.addEventListener('submit', event => {
      event.preventDefault();
      const found = findRecord(input.value);
      if (found.error) { showError(found.error); return; }
      renderRecord(found.record);
      window.scrollTo({top: 0, behavior: 'smooth'});
    });
    document.querySelectorAll('.quick button').forEach(button => {
      button.addEventListener('click', () => {
        input.value = button.dataset.code;
        form.requestSubmit();
      });
    });
    windowButtons.forEach(button => {
      button.addEventListener('click', () => applyWindow(button.dataset.window));
    });
    tableSearch.addEventListener('input', renderTable);
    tableSort.addEventListener('change', () => { sortKey = tableSort.value; renderTable(); });
    document.querySelectorAll('thead th[data-sort]').forEach(th => {
      th.addEventListener('click', () => {
        sortKey = th.dataset.sort;
        tableSort.value = sortKey;
        renderTable();
      });
    });
    tableBody.addEventListener('click', event => {
      const row = event.target.closest('tr[data-code]');
      if (!row) return;
      renderRecord(byCode.get(row.dataset.code));
      window.scrollTo({top: 0, behavior: 'smooth'});
    });
    applyWindow(currentWindowId, false);
    const initial = byCode.get('510300') || currentWindow.etfs[0];
    if (initial) renderRecord(initial); else renderTable();
  </script>
</body>
</html>
'''
    return (page
             .replace('__AS_OF__', str(as_of))
             .replace('__GENERATED__', str(generated_at))
             .replace('__COUNT__', str(count))
             .replace('__CANDIDATE_COUNT__', str(payload.get('candidateAssetCount', 0)))
             .replace('__HOLDING__', str(horizon))
            .replace('__PROFILE__', str(payload.get('profileVersion') or ''))
            .replace('__RELEASE__', str(payload.get('assetReleaseVersion') or '—'))
            .replace('__WINDOW_BUTTONS__', window_buttons)
            .replace('__PAYLOAD__', serialized))


def _counts(values) -> dict[str, int]:
    counter = Counter(value for value in values if value is not None)
    return {key: counter[key] for key in sorted(counter)}


def _display_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def build_receipt(
    payload: dict,
    *,
    output_path: Path,
    artifact_bytes: bytes,
    root: Path = ROOT,
) -> dict:
    """Build a self-contained provenance receipt for the generated artifact."""
    windows = []
    code_sets = []
    for window in payload["windows"]:
        records = window["etfs"]
        codes = sorted(str(record["code"]) for record in records)
        code_sets.append(tuple(codes))
        starts = [record["effectiveStart"] for record in records if record.get("effectiveStart")]
        ends = [record["effectiveEnd"] for record in records if record.get("effectiveEnd")]
        observations = [record["n"] for record in records if record.get("n") is not None]
        windows.append({
            "id": window["id"],
            "label": window["label"],
            "lookbackYears": window["lookbackYears"],
            "etfCount": len(records),
            "calculationStatusCounts": _counts(record.get("calculation") for record in records),
            "dataQualityStatusCounts": _counts(record.get("quality") for record in records),
            "assetAdmissionKindCounts": _counts(
                record.get("assetAdmissionKind") for record in records
            ),
            "effectiveWindow": {
                "minStart": min(starts) if starts else None,
                "maxEnd": max(ends) if ends else None,
            },
            "effectiveEndCounts": _counts(record.get("effectiveEnd") for record in records),
            "observationCounts": {
                "min": min(observations) if observations else None,
                "max": max(observations) if observations else None,
            },
            "undefinedMetricRecordCount": sum(
                bool(record.get("undefined")) for record in records
            ),
        })
    first_codes = list(code_sets[0]) if code_sets else []
    return {
        "schemaVersion": 1,
        "productId": "etf-risk-calculator",
        "generatedBy": "scripts/exploration/etf_risk_calculator_report.py",
        "generatedAt": payload["generatedAt"],
        "generatedAtIso": payload.get("generatedAtIso"),
        "asOf": payload["asOf"],
        "algorithm": {
            "profileVersion": payload["profileVersion"],
            "operatorVersion": payload["operatorVersion"],
            "calculatorVersion": payload["calculatorVersion"],
            "hplrHorizonDays": payload["hplrHorizonDays"],
        },
        "inputAssets": {
            "assetReleaseVersion": payload["assetReleaseVersion"],
            "assetManifest": payload["assetManifest"],
            "assetManifestSha256": payload["assetManifestSha256"],
            "assetSources": payload["assetSources"],
            "candidateAssetCount": payload["candidateAssetCount"],
            "candidateEvaluations": payload.get("candidateDecisions", []),
        },
        "calculationScope": {
            "defaultWindow": payload["defaultWindow"],
            "assetCount": len(first_codes),
            "allWindowsSameCodeSet": len(set(code_sets)) == 1,
            "codes": first_codes,
            "windows": windows,
        },
        "artifact": {
            "path": _display_path(output_path, root),
            "sha256": hashlib.sha256(artifact_bytes).hexdigest(),
            "bytes": len(artifact_bytes),
        },
    }


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f".{os.getpid()}.tmp")
    try:
        temporary.write_bytes(data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=OUTPUT)
    parser.add_argument('--receipt', type=Path, default=None)
    args = parser.parse_args(argv)
    payload = build_payload()
    output = args.output
    receipt_path = args.receipt or output.with_name(RECEIPT_NAME)
    if receipt_path.resolve() == output.resolve():
        raise ValueError("receipt path must differ from the HTML output path")
    artifact_bytes = render(payload).encode("utf-8")
    _write_atomic(output, artifact_bytes)
    receipt = build_receipt(
        payload, output_path=output, artifact_bytes=artifact_bytes
    )
    receipt_bytes = (
        json.dumps(receipt, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    _write_atomic(receipt_path, receipt_bytes)
    print(
        f"Wrote {output} ({len(payload['windows'][0]['etfs'])} ETFs x "
        f"{len(payload['windows'])} windows, data through {payload['asOf']}); "
        f"sha256 {hashlib.sha256(artifact_bytes).hexdigest()}"
    )
    print(
        f"Wrote {receipt_path} (receipt sha256 "
        f"{hashlib.sha256(receipt_bytes).hexdigest()})"
    )


if __name__ == "__main__":
    main()
