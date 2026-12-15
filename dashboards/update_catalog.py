"""Refresh the local dashboard catalog from the latest available report artifacts."""
from __future__ import annotations

from datetime import date, datetime
from html import escape
import fcntl
from uuid import uuid4
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.parse import quote


ROOT = Path(__file__).resolve().parents[1]
CATALOG = Path(__file__).resolve().parent / "index.html"

# Same portable red AK mark used by the formal daily report.
FAVICON_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
               '<title>AK</title><rect width="64" height="64" rx="12" fill="#C0392B"/>'
               '<path d="M8 46 20 16 32 46 M12 36H28 M39 16V46 M55 16 39 31 55 46" '
               'fill="none" stroke="#FFFFFF" stroke-width="4.5" stroke-linecap="round" '
               'stroke-linejoin="round"/></svg>')
FAVICON_LINK = '<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,' + quote(FAVICON_SVG, safe='') + '">'


def format_date(value: str | None) -> str:
    if not value:
        return "暂无数据日期"
    try:
        return date.fromisoformat(value[:10]).strftime("%Y-%m-%d")
    except ValueError:
        return "日期未知"


def modified_label(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")


def modified_time(path: Path | None) -> float:
    return path.stat().st_mtime if path is not None and path.is_file() else 0.0


def data_date_key(value: str | None) -> int:
    try:
        return date.fromisoformat(str(value)[:10]).toordinal()
    except (TypeError, ValueError):
        return 0


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def date_from_compact(value: str | None) -> str | None:
    if value and re.fullmatch(r"\d{8}", value):
        return f"{value[:4]}-{value[4:6]}-{value[6:8]}"
    return value


def daily_entry() -> dict:
    output = ROOT / "outputs"
    publication = output / "run_day/publication.json"
    report = None
    data_date = None
    if publication.is_file():
        payload = json.loads(publication.read_text(encoding="utf-8"))
        data_date = date_from_compact(payload.get("trade_date"))
        if data_date:
            candidate = output / "observation" / f"observation_{data_date.replace('-', '')}.html"
            if candidate.is_file():
                report = candidate
    if report is None:
        candidates = sorted((output / "observation").glob("observation_*.html"))
        if candidates:
            report = max(candidates, key=lambda path: path.stat().st_mtime)
            data_date = re.sub(r"(\d{4})(\d{2})(\d{2})", r"\1-\2-\3", report.stem.split("_")[-1])
    return {
        "id": "market-facts-daily",
        "title": "Market Facts 日报",
        "subtitle": "统一交易日 · 数据质量 · 市场观察",
        "kind": "正式日报",
        "description": "最后一期已发布日报。日报发布暂时暂停，恢复后由目录刷新指向最新批次。",
        "thumbnail": "daily",
        "report": report,
        "data_date": data_date,
        "updated": modified_label(report) if report else None,
        "updated_at": modified_time(report),
        "status_label": "发布暂停" if report else "报告缺失",
        "status_class": "paused" if report else "unavailable",
        "command": "make run-day",
    }


def basket_entry() -> dict:
    pointer = ROOT / "data/hub/basket_comparison.json"
    report = None
    data_date = None
    status_label = "待生成"
    status_class = "unavailable"
    if pointer.is_file():
        payload = json.loads(pointer.read_text(encoding="utf-8"))
        folder = (ROOT / payload["directory"]).resolve()
        candidate = folder / "basket_compare.html"
        manifest_path = folder / "comparison_manifest.json"
        if candidate.is_file() and manifest_path.is_file() \
                and sha256(candidate) == payload.get("report_sha256") \
                and sha256(manifest_path) == payload.get("manifest_sha256"):
            report = candidate
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            data_date = manifest.get("end")
            status_label = "研究快照"
            status_class = "ready"
        else:
            status_label = "校验失败"
            status_class = "paused"
    return {
        "id": "basket-compare-v2",
        "title": "Basket Compare V2",
        "subtitle": "研究主线 · 相对强弱与结构",
        "kind": "专题研究",
        "description": "7 个研究篮子 + 高现金流参照；季度再平衡为默认结构口径，买入持有为对照。不是实际组合收益。",
        "thumbnail": "basket",
        "report": report,
        "data_date": data_date,
        "updated": modified_label(report) if report else None,
        "updated_at": modified_time(report),
        "status_label": status_label,
        "status_class": status_class,
        "command": "make basket-refresh START=YYYY-MM-DD END=YYYY-MM-DD",
    }


def etf_volume_entry() -> dict:
    latest = ROOT / "data/sources/etf_adjusted/v1.1/watchlist_daily_750k/latest/etf_volume_watch.html"
    standalone = CATALOG.with_name("etf_volume_watch.html")
    report = latest if latest.is_file() else standalone if standalone.is_file() else None
    data_date = None
    if report == latest:
        report = latest.resolve(strict=True)
        receipt = json.loads(report.with_name("release.json").read_text())
        if (report.parent.parent != (latest.parent.parent / "versions").resolve()
                or receipt["status"] != "ACCEPTED"
                or sha256(report) != receipt["files"][report.name]):
            raise ValueError("Invalid ETF release")
        data_date = receipt["trade_date"]
        if f"<title>75万手 ETF 均线观察 · {data_date}</title>" not in report.read_text():
            raise ValueError("ETF report date mismatch")
    elif report:
        title = re.search(r"<title>75万手 ETF 均线观察 · (\d{4}-\d{2}-\d{2})</title>",
                          report.read_text(encoding="utf-8"))
        if title:
            data_date = title.group(1)
    return {
        "id": "etf-volume-watch",
        "title": "75万手 ETF 均线观察",
        "subtitle": "固定样本 · FAF 分类 · ashare-cycle 关注指数",
        "kind": "专题研究",
        "description": ("查看 2026-11-20 成交量至少 75 万手的固定 ETF 样本，按 FAF 功能类别浏览；"
                        "ashare-cycle 核心观察对象以色块标注。目录指向每日发布的最新已验收版本。" if latest.is_file() else
                        "查看 2026-11-20 成交量至少 75 万手的固定 ETF 样本，按 FAF 功能类别浏览；"
                        "当前显示历史价格口径验收快照。"),
        "thumbnail": "etf",
        "report": report,
        "data_date": data_date,
        "updated": modified_label(report) if report else None,
        "updated_at": modified_time(report),
        "command": "make watchlist-daily WATCHLIST_FLAGS=\"--date YYYY-MM-DD --publish\"",
    }


def etf_risk_calculator_entry() -> dict:
    report = ROOT / "data/audits/etf_risk_calculator/etf_risk_calculator.html"
    data_date = None
    if report.is_file():
        page = report.read_text(encoding="utf-8", errors="ignore")[:200_000]
        found = re.search(
            r'<meta name="data-date" content="(\d{4}-\d{2}-\d{2})">', page
        )
        if found:
            data_date = found.group(1)
    return {
        "id": "etf-risk-calculator",
        "title": "ETF 风险计算器",
        "subtitle": "ETF Risk Profile V1.3 · 幅度×频率×时间×持有亏损频率 · HPLR-40D",
        "kind": "本地工具",
        "description": "输入六位 ETF 代码，切换近1年、近2年或全部可用历史窗口，查看最新观察池复权行情下的四项核心风险：最大回撤（MDD）、下跌交易日占比（DDR）、最长回撤持续时间（Longest Drawdown Duration / LDD）与固定 40 交易日滚动持有亏损率（HPLR-40D）；离线静态快照。",
        "thumbnail": "risk",
        "report": report if report.is_file() else None,
        "data_date": data_date,
        "updated": modified_label(report) if report.is_file() else None,
        "updated_at": modified_time(report),
        "status_label": "离线工具" if report.is_file() else "待生成",
        "status_class": "fixed" if report.is_file() else "unavailable",
        "command": ".venv/bin/python scripts/exploration/etf_risk_calculator_report.py && make dashboards-index",
    }


def ic500_entry() -> dict:
    report = ROOT / "data/audits/ic500_trend/ic500_trend_full.html"
    data_date = None
    if report.is_file():
        head = report.read_text(encoding="utf-8", errors="ignore")[:200_000]
        found = re.findall(r"数据截至\s*(\d{4}-\d{2}-\d{2})", head)
        if found:
            data_date = max(found)
    return {
        "id": "ic500-trend-full",
        "title": "IC500 Full Trend",
        "subtitle": "IC 合约 · 期限结构与基差",
        "kind": "专题研究",
        "description": "中证500 股指期货全历史、四合约期限结构与基差；固定日期专题，不自动更新。",
        "thumbnail": "futures",
        "report": report if report.is_file() else None,
        "data_date": data_date,
        "updated": modified_label(report) if report.is_file() else None,
        "updated_at": modified_time(report),
        "status_label": "固定专题" if report.is_file() else "待生成",
        "status_class": "fixed" if report.is_file() else "unavailable",
        "command": ".venv/bin/python scripts/exploration/ic500_trend_full.py --inline --output data/audits/ic500_trend/ic500_trend_full.html",
    }


def ashape_entry() -> dict:
    base = ROOT / "data/audits/a_shape_v2"
    folders = sorted(base.glob("official-*"))
    folder = folders[-1] if folders else base / "official-20261123"
    report = folder / "a_shape_v2_report.html"
    receipt = folder / "receipt.json"
    data_date = None
    if receipt.is_file():
        payload = json.loads(receipt.read_text(encoding="utf-8"))
        ends = [scope.get("end") for scope in payload.get("indices", {}).values() if scope.get("end")]
        data_date = max(ends) if ends else None
    return {
        "id": "a-shape-v2",
        "title": "A-Shape V2",
        "subtitle": "历史价格形态 · 多尺度扫描",
        "kind": "专题研究",
        "description": "对中证500、中证1000 和科创50 的历史 A 字形态做量化扫描；分数是形态相似度，不是概率或交易信号。",
        "thumbnail": "ashape",
        "report": report if report.is_file() else None,
        "data_date": data_date,
        "updated": modified_label(report) if report.is_file() else None,
        "updated_at": modified_time(report),
        "status_label": "固定专题" if report.is_file() else "待生成",
        "status_class": "fixed" if report.is_file() else "unavailable",
        "command": "重跑扫描后：.venv/bin/python scripts/exploration/a_shape_v2_report.py",
    }


def new_energy_entry() -> dict:
    report = ROOT / "data/audits/new_energy_industry_watch/new_energy_industry_watch.html"
    data_date = None
    if report.is_file():
        page = report.read_text(encoding="utf-8", errors="ignore")[:200_000]
        found = re.search(r"(?:(?:主)?行情)?快照截至\s*(\d{4}-\d{2}-\d{2})", page)
        if found:
            data_date = found.group(1)
    return {
        "id": "new-energy-industry-watch",
        "title": "新能源汽车产业观察",
        "subtitle": "产业链分段 · ETF 历史范围",
        "kind": "专题研究",
        "description": "四支 ETF 观察产业链；智能汽车 ETF（159888）为整车主题备选，科创芯片设计 ETF 为智能化补充。",
        "thumbnail": "energy",
        "report": report,
        "data_date": data_date,
        "updated": modified_label(report) if report.is_file() else None,
        "updated_at": modified_time(report),
        "status_label": "专题快照" if report.is_file() else "待生成",
        "status_class": "fixed" if report.is_file() else "unavailable",
        "command": ".venv/bin/python scripts/exploration/new_energy_industry_watch.py",
    }


def csi500_entry() -> dict:
    manifest_path = ROOT / "scripts/exploration/a_share_index_technical_analysis/sources.json"
    report = ROOT / "data/audits/a_share_index_technical_analysis/csi500_price_channel.html"
    entry = {
        "id": "csi500-price-channel",
        "title": "ashare-cycle",
        "subtitle": "市场周期与价格空间研究",
        "kind": "市场研究",
        "description": "结合核心指数的均线偏离、历史价格轨道和 ETF 对照，判断市场处于什么位置。",
        "thumbnail": "channel",
        "report": report,
        "data_date": None,
        "updated": modified_label(report) if report.is_file() else None,
        "updated_at": modified_time(report),
        "command": ".venv/bin/python scripts/exploration/a_share_index_technical_analysis/updater.py",
    }
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entry["title"] = manifest.get("topic", entry["title"])
        entry["subtitle"] = manifest.get("subtitle", entry["subtitle"])
        indices = manifest.get("indices", {})
        ends = [indices[code].get("end") for code in ("000905", "000852") if code in indices]
        if manifest.get("core_cards"):
            ends.extend(indices[code]["end"] for code in ("000688", "931643"))
            ends.extend(scope["end"] for scope in manifest["etf_overlays"].values())
            ends.append(format_date(manifest["core_cards"]["trade_date"]))
        entry["data_date"] = min(ends) if ends else None
    return entry


def holdings_entry() -> dict:
    base = ROOT / "data/audits/holdings_dashboard"
    candidates = []
    if base.is_dir():
        for report in base.glob("[0-9]*/holdings_daily.html"):
            folder_date = report.parent.name
            if not re.fullmatch(r"\d{8}", folder_date) or not report.is_file():
                continue
            candidates.append((folder_date, report))

    report = None
    report_date = None
    if candidates:
        folder_date, report = max(candidates, key=lambda item: item[0])
        report_date = f"{folder_date[:4]}-{folder_date[4:6]}-{folder_date[6:8]}"

    return {
        "id": "holdings-dashboard",
        "title": "Holdings Dashboard",
        "subtitle": "持仓资产 · 日线与成交标记",
        "kind": "个人看板",
        "description": "按资产分组查看收盘走势、最新价格与已记录的成交标记。",
        "thumbnail": "holdings",
        "report": report,
        "data_date": report_date,
        "updated": modified_label(report) if report else None,
        "updated_at": modified_time(report),
        "command": "重建 Data App 并导出 HTML 后执行 make dashboards-index",
    }


def az_position_entry() -> dict:
    base = ROOT / "data/audits/az_position_watch"
    candidates = [path for path in base.glob("*/az_position_watch.html")
                  if path.is_file() and data_date_key(date_from_compact(path.parent.name))]
    report = max(candidates, key=lambda path: path.parent.name, default=None)
    return {
        "id": "az-position-watch",
        "title": "AZ 仓位观察",
        "subtitle": "A 股与港股 · 持仓估值",
        "kind": "个人看板",
        "description": "查看持股数量、收盘市值、现金与仓内权重，并核对港股汇率折算。",
        "thumbnail": "holdings",
        "report": report,
        "data_date": date_from_compact(report.parent.name) if report else None,
        "updated": modified_label(report) if report else None,
        "updated_at": modified_time(report),
        "command": ".venv/bin/python scripts/exploration/az_position_watch.py --snapshot "
                   "data/audits/az_position_watch/YYYYMMDD/snapshot.json",
    }


def thumbnail(kind: str) -> str:
    if kind == "energy":
        return '''<svg viewBox="0 0 640 260" role="img" aria-label="新能源汽车产业链 ETF 走势预览">
          <rect width="640" height="260" rx="18" fill="#F7FBFD"/>
          <path d="M48 54H592M48 108H592M48 162H592M48 216H592" stroke="#E4EDF2" stroke-width="2"/>
          <path d="M54 202 103 187 151 194 198 162 248 170 297 135 347 148 396 107 445 120 494 84 544 78 590 59" fill="none" stroke="#174A7C" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M54 213 103 198 151 180 198 187 248 151 297 158 347 126 396 138 445 99 494 108 544 82 590 91" fill="none" stroke="#2D8BBF" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M294 218 344 194 394 202 444 162 494 173 544 134 590 143" fill="none" stroke="#39846B" stroke-width="3" stroke-dasharray="6 6" stroke-linecap="round"/>
          <circle cx="590" cy="59" r="6" fill="#D79A36" stroke="#FFF" stroke-width="3"/>
        </svg>'''
    if kind == "etf":
        return '''<svg viewBox="0 0 640 260" role="img" aria-label="ETF 分类表格示意">
          <rect width="640" height="260" rx="18" fill="#F7FBFD"/>
          <rect x="48" y="28" width="96" height="28" rx="6" fill="#7ECDEB"/>
          <path d="M160 42h96m16 0h96m16 0h96m16 0h96" stroke="#DDEFF8" stroke-width="28"/>
          <rect x="48" y="70" width="544" height="160" rx="8" fill="#FFF" stroke="#E4EDF2" stroke-width="2"/>
          <path d="M48 110h544M48 150h544M48 190h544M230 70v160M412 70v160" stroke="#E4EDF2" stroke-width="2"/>
          <path d="M70 90h96m88 0h64m114 0h108" stroke="#174A7C" stroke-width="7" stroke-linecap="round"/>
          <path d="M432 130h126m-126 40h90m-90 40h54" stroke="#2D8BBF" stroke-width="7" stroke-linecap="round"/>
        </svg>'''
    if kind == "channel":
        return '''<svg viewBox="0 0 640 260" role="img" aria-label="指数价格轨道图预览">
          <rect width="640" height="260" rx="18" fill="#F7FBFD"/>
          <path d="M48 50H594M48 105H594M48 160H594M48 215H594" stroke="#E4EDF2" stroke-width="2"/>
          <path d="M50 207 105 194 154 180 210 166 259 152 316 138 371 121 423 108 482 90 535 77 590 61" fill="none" stroke="#174A7C" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M72 170 590 53" fill="none" stroke="#2D8BBF" stroke-width="4" stroke-linecap="round"/>
          <path d="M72 222 590 133" fill="none" stroke="#80579B" stroke-width="4" stroke-linecap="round"/>
          <path d="M72 196 590 93" fill="none" stroke="#94A0AA" stroke-width="3" stroke-dasharray="5 9"/>
          <circle cx="590" cy="61" r="7" fill="#D79A36" stroke="#FFF" stroke-width="3"/>
        </svg>'''
    if kind == "basket":
        return '''<svg viewBox="0 0 640 260" role="img" aria-label="研究篮子净值曲线预览">
          <rect width="640" height="260" rx="18" fill="#F7FBFD"/>
          <path d="M48 58H594M48 113H594M48 168H594M48 223H594" stroke="#E4EDF2" stroke-width="2"/>
          <path d="M50 208 100 190 150 196 200 166 250 158 300 132 350 137 400 110 450 103 500 84 550 78 590 61" fill="none" stroke="#174A7C" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M50 214 100 205 150 202 200 184 250 181 300 163 350 160 400 143 450 136 500 127 550 118 590 109" fill="none" stroke="#2D8BBF" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M50 218 100 210 150 213 200 196 250 191 300 184 350 179 400 166 450 169 500 152 550 145 590 135" fill="none" stroke="#80579B" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M50 206 100 198 150 192 200 182 250 174 300 165 350 158 400 146 450 141 500 132 550 121 590 112" fill="none" stroke="#D79A36" stroke-width="3" stroke-dasharray="6 6" stroke-linecap="round"/>
          <circle cx="590" cy="61" r="7" fill="#D79A36" stroke="#FFF" stroke-width="3"/>
        </svg>'''
    if kind == "daily":
        return '''<svg viewBox="0 0 640 260" role="img" aria-label="市场观察日报版面预览">
          <rect width="640" height="260" rx="18" fill="#F7FBFD"/>
          <rect x="28" y="24" width="584" height="212" rx="12" fill="#FFF" stroke="#E4EDF2" stroke-width="2"/>
          <rect x="48" y="42" width="108" height="9" rx="4" fill="#7ECDEB"/>
          <rect x="48" y="62" width="246" height="18" rx="5" fill="#174A7C" opacity=".9"/>
          <rect x="48" y="93" width="160" height="7" rx="3" fill="#DDEFF8"/>
          <rect x="48" y="112" width="168" height="54" rx="8" fill="#DDEFF8"/>
          <rect x="228" y="112" width="168" height="54" rx="8" fill="#DDEFF8"/>
          <rect x="408" y="112" width="168" height="54" rx="8" fill="#FFF9EF" stroke="#F0DFC2"/>
          <rect x="62" y="124" width="52" height="9" rx="4" fill="#174A7C"/>
          <rect x="242" y="124" width="52" height="9" rx="4" fill="#174A7C"/>
          <rect x="422" y="124" width="52" height="9" rx="4" fill="#D79A36"/>
          <path d="M48 186H576M48 207H576" stroke="#EDF1F3" stroke-width="2"/>
          <rect x="48" y="196" width="300" height="6" rx="3" fill="#E1E8EC"/>
          <rect x="48" y="216" width="360" height="6" rx="3" fill="#E1E8EC"/>
        </svg>'''
    if kind == "futures":
        return '''<svg viewBox="0 0 640 260" role="img" aria-label="股指期货期限结构预览">
          <rect width="640" height="260" rx="18" fill="#F7FBFD"/>
          <path d="M54 54H592M54 108H592M54 162H592M54 216H592" stroke="#E4EDF2" stroke-width="2"/>
          <path d="M84 200 196 184 308 162 420 138 532 112" fill="none" stroke="#174A7C" stroke-width="5" stroke-linecap="round"/>
          <path d="M84 184 196 176 308 165 420 149 532 132" fill="none" stroke="#2D8BBF" stroke-width="4" stroke-linecap="round"/>
          <path d="M84 166 196 160 308 151 420 141 532 130" fill="none" stroke="#80579B" stroke-width="4" stroke-linecap="round"/>
          <path d="M84 148 196 145 308 140 420 135 532 128" fill="none" stroke="#D79A36" stroke-width="4" stroke-linecap="round"/>
          <path d="M84 214 196 208 308 201 420 194 532 187" fill="none" stroke="#94A0AA" stroke-width="3" stroke-dasharray="5 8"/>
          <circle cx="84" cy="200" r="5" fill="#174A7C"/><circle cx="532" cy="112" r="6" fill="#174A7C" stroke="#FFF" stroke-width="2"/>
          <circle cx="532" cy="128" r="5" fill="#D79A36"/>
        </svg>'''
    if kind == "risk":
        return '''<svg viewBox="0 0 640 260" role="img" aria-label="ETF 风险画像示意">
          <rect width="640" height="260" rx="18" fill="#F7FBFD"/>
          <path d="M48 54H592M48 108H592M48 162H592M48 216H592" stroke="#E4EDF2" stroke-width="2"/>
          <path d="M54 82 116 72 170 92 228 86 286 124 342 112 398 170 454 146 508 110 530 118 590 86" fill="none" stroke="#174A7C" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M342 112 398 170 454 146 508 110 530 118 590 86 590 216 342 216Z" fill="#7ECDEB" opacity=".28"/>
          <path d="M342 112 398 170" fill="none" stroke="#D79A36" stroke-width="4" stroke-linecap="round"/>
          <circle cx="398" cy="170" r="7" fill="#D79A36" stroke="#FFF" stroke-width="3"/>
          <rect x="54" y="232" width="92" height="16" rx="8" fill="#DDEFF8"/>
          <rect x="160" y="232" width="92" height="16" rx="8" fill="#DDEFF8"/>
          <rect x="266" y="232" width="92" height="16" rx="8" fill="#DDEFF8"/>
          <rect x="372" y="232" width="92" height="16" rx="8" fill="#FBEBCF"/>
          <rect x="478" y="232" width="92" height="16" rx="8" fill="#DDEFF8"/>
        </svg>'''
    if kind == "ashape":
        return '''<svg viewBox="0 0 640 260" role="img" aria-label="历史 A 字形态扫描预览">
          <rect width="640" height="260" rx="18" fill="#F7FBFD"/>
          <path d="M54 54H592M54 108H592M54 162H592M54 216H592" stroke="#E4EDF2" stroke-width="2"/>
          <path d="M58 198 108 188 158 154 198 86 238 132 288 158 338 206" fill="none" stroke="#174A7C" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
          <circle cx="198" cy="86" r="7" fill="#D79A36" stroke="#FFF" stroke-width="3"/>
          <path d="M246 216 296 188 346 162 382 118 418 154 468 186 518 214" fill="none" stroke="#2D8BBF" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
          <circle cx="382" cy="118" r="7" fill="#D79A36" stroke="#FFF" stroke-width="3"/>
          <path d="M388 226 438 210 488 194 518 168 548 194 578 214 606 230" fill="none" stroke="#80579B" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
          <circle cx="518" cy="168" r="7" fill="#D79A36" stroke="#FFF" stroke-width="3"/>
          <path d="M54 230H606" stroke="#DDE8ED" stroke-width="2"/>
        </svg>'''
    return '''<svg viewBox="0 0 640 260" role="img" aria-label="持仓资产日线图预览">
      <rect width="640" height="260" rx="18" fill="#F7FBFD"/>
      <rect x="24" y="24" width="188" height="212" rx="12" fill="#FFF" stroke="#E4EDF2" stroke-width="2"/>
      <rect x="226" y="24" width="188" height="212" rx="12" fill="#FFF" stroke="#E4EDF2" stroke-width="2"/>
      <rect x="428" y="24" width="188" height="212" rx="12" fill="#FFF" stroke="#E4EDF2" stroke-width="2"/>
      <path d="M42 185 66 172 89 180 111 137 136 148 161 103 193 76" fill="none" stroke="#174A7C" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="M244 166 269 154 292 158 316 123 340 133 366 91 395 103" fill="none" stroke="#2D8BBF" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="M446 191 471 176 494 181 518 147 542 123 568 132 597 74" fill="none" stroke="#80579B" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="136" cy="148" r="6" fill="#D79A36"/><circle cx="340" cy="133" r="6" fill="#D79A36"/><circle cx="542" cy="123" r="6" fill="#D79A36"/>
    </svg>'''


def card(entry: dict) -> str:
    report = entry["report"]
    available = report is not None and report.is_file()
    status = entry.get("status_label") or ("可打开" if available else "报告未生成")
    status_class = entry.get("status_class") or ("ready" if available else "unavailable")
    report_link = ""
    if available:
        href = Path(os.path.relpath(report, CATALOG.parent)).as_posix()
        report_link = f'<a class="open-link" href="{escape(href, quote=True)}">打开看板 <span aria-hidden="true">↗</span></a>'
    else:
        report_link = '<span class="open-link disabled" aria-disabled="true">暂不可用</span>'

    data_date = format_date(entry.get("data_date"))
    updated = escape(entry.get("updated") or "尚未生成", quote=True)
    return f'''<article class="dashboard-card" id="{escape(entry["id"], quote=True)}">
      <div class="preview preview-{escape(entry["thumbnail"], quote=True)}">{thumbnail(entry["thumbnail"])}</div>
      <div class="card-body">
        <div class="card-kicker"><span>{escape(entry["kind"])}</span><span class="status {escape(status_class, quote=True)}">{escape(status)}</span></div>
        <h2>{escape(entry["title"])}</h2>
        <p class="subtitle">{escape(entry["subtitle"])}</p>
        <p class="description">{escape(entry["description"])}</p>
        <div class="meta"><span>数据截至 <strong>{escape(data_date)}</strong></span><span>页面生成 <strong>{updated}</strong></span></div>
        <div class="card-actions">{report_link}<span class="local-mark">本机文件</span></div>
      </div>
    </article>'''


def render(entries: list[dict]) -> str:
    now = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
    cards = "\n".join(card(entry) for entry in entries)
    manual_rows = "".join(
        f"<tr><td>{escape(entry['title'])}</td><td><code>{escape(entry.get('command', '见 README'))}</code></td></tr>"
        for entry in entries
    )
    available = sum(entry["report"] is not None and entry["report"].is_file() for entry in entries)
    return f'''<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light">
  <title>AKsignal · 本地看板</title>
  {FAVICON_LINK}
  <style>
    :root {{
      color-scheme: light;
      --blue: #174A7C; --deep-blue: #06213D; --cyan: #7ECDEB;
      --light-blue: #DDEFF8; --cream: #FFF9EF; --gold: #D79A36;
      --text: #1F2D3D; --muted: #6B7C8F; --card: #FFFFFF;
    }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; background: linear-gradient(145deg, #F4FAFD 0%, var(--cream) 78%); color: var(--text); font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", sans-serif; }}
    .page {{ width: min(1120px, calc(100% - 40px)); margin: 0 auto; padding: 44px 0 32px; }}
    header {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 24px; margin-bottom: 30px; }}
    .eyebrow {{ color: var(--blue); font-size: 12px; font-weight: 750; letter-spacing: .12em; text-transform: uppercase; }}
    h1 {{ margin: 9px 0 8px; color: var(--deep-blue); font-size: clamp(32px, 5vw, 48px); letter-spacing: -.04em; line-height: 1.1; }}
    .intro {{ max-width: 650px; margin: 0; color: var(--muted); font-size: 15px; line-height: 1.7; }}
    .brand {{ flex: none; width: 46px; height: 46px; display: grid; place-items: center; border: 1px solid #C8DFEB; border-radius: 15px 12px 16px 11px; background: #FFF; color: var(--blue); font-size: 13px; font-weight: 800; box-shadow: 2px 3px 0 #DDEFF8; transform: rotate(-3deg); }}
    .summary {{ display: flex; align-items: center; gap: 10px; margin: 0 0 8px; color: var(--muted); font-size: 13px; }}
    .summary strong {{ color: var(--blue); font-size: 19px; }}
    .summary-dot {{ width: 5px; height: 5px; border-radius: 50%; background: var(--gold); }}
    .hint {{ margin: 0 0 17px; color: var(--muted); font-size: 11px; line-height: 1.6; }}
    .hint code {{ padding: 2px 5px; border-radius: 4px; background: #FFF; border: 1px solid #E1E8EC; color: var(--blue); font-size: 10px; }}
    .hint a {{ color: var(--blue); text-decoration: none; border-bottom: 1px solid #B9D9E8; }}
    .grid {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 20px; }}
    .manual {{ margin-top: 20px; padding: 14px 18px; border: 1px solid #DDE8ED; border-radius: 14px; background: #FFF; }}
    .manual summary {{ cursor: pointer; color: var(--blue); font-size: 12px; font-weight: 700; }}
    .manual p {{ margin: 10px 0; color: var(--muted); font-size: 11px; line-height: 1.6; }}
    .manual table {{ width: 100%; border-collapse: collapse; font-size: 11px; }}
    .manual td {{ padding: 7px 8px; border-top: 1px solid #EDF1F3; vertical-align: top; }}
    .manual td:first-child {{ width: 150px; color: var(--text); font-weight: 600; }}
    .manual code {{ color: var(--blue); word-break: break-all; }}
    .dashboard-card {{ overflow: hidden; border: 1px solid #DDE8ED; border-radius: 17px; background: var(--card); box-shadow: 0 12px 30px #174A7C0D; transition: transform .18s ease, box-shadow .18s ease; }}
    .dashboard-card:hover {{ transform: translateY(-3px); box-shadow: 0 16px 34px #174A7C17; }}
    .preview {{ height: 184px; padding: 14px 14px 0; background: linear-gradient(180deg, #EDF7FB, #F9FCFD); }}
    .preview svg {{ width: 100%; height: 100%; display: block; }}
    .card-body {{ padding: 17px 19px 18px; }}
    .card-kicker, .meta, .card-actions {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; }}
    .card-kicker {{ color: var(--blue); font-size: 11px; font-weight: 700; letter-spacing: .04em; }}
    .status {{ padding: 4px 8px; border-radius: 99px; font-size: 10px; letter-spacing: 0; }}
    .status.ready {{ background: #EAF5EE; color: #32704C; }}
    .status.paused {{ background: #FFF3E5; color: #8A5B20; }}
    .status.fixed {{ background: #EAF3F8; color: #245B7A; }}
    .status.unavailable {{ background: #F1F3F5; color: #7A8792; }}
    h2 {{ margin: 11px 0 3px; color: var(--deep-blue); font-size: 21px; letter-spacing: -.02em; }}
    .subtitle {{ margin: 0; color: var(--blue); font-size: 13px; font-weight: 600; }}
    .description {{ min-height: 42px; margin: 12px 0 14px; color: var(--muted); font-size: 13px; line-height: 1.6; }}
    .meta {{ justify-content: flex-start; flex-wrap: wrap; padding: 11px 0; border-top: 1px solid #EDF1F3; color: var(--muted); font-size: 11px; }}
    .meta strong {{ margin-left: 3px; color: var(--text); font-weight: 650; }}
    .card-actions {{ margin-top: 3px; }}
    .open-link {{ display: inline-flex; align-items: center; gap: 8px; min-height: 38px; padding: 0 14px; border-radius: 9px; background: var(--blue); color: #FFF; font-size: 12px; font-weight: 700; text-decoration: none; transition: background .15s ease; }}
    .open-link:hover {{ background: var(--deep-blue); }}
    .open-link:focus-visible {{ outline: 3px solid var(--cyan); outline-offset: 3px; }}
    .open-link.disabled {{ background: #9AA9B5; cursor: not-allowed; }}
    .local-mark {{ color: var(--muted); font-size: 11px; }}
    footer {{ display: flex; justify-content: space-between; gap: 16px; margin-top: 25px; padding-top: 14px; border-top: 1px solid #DDE8ED; color: var(--muted); font-size: 11px; }}
    @media (max-width: 1040px) {{ .grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} }}
    @media (max-width: 720px) {{ .page {{ width: min(100% - 24px, 560px); padding-top: 28px; }} .grid {{ grid-template-columns: 1fr; gap: 14px; }} header {{ margin-bottom: 22px; }} .preview {{ height: 170px; }} }}
    @media (prefers-reduced-motion: reduce) {{ *, *::before, *::after {{ scroll-behavior: auto !important; transition-duration: .01ms !important; }} }}
  </style>
</head>
<body>
  <main class="page">
    <header>
      <div>
        <div class="eyebrow">AKsignal · Local dashboards</div>
        <h1>研究看板</h1>
        <p class="intro">常用页面的本地入口。报告数据留在本机，选择卡片即可打开对应页面。</p>
      </div>
      <div class="brand" aria-label="ZH mark">ZH</div>
    </header>
    <p class="summary"><strong>{available:02d}</strong> 个可用看板 <span class="summary-dot"></span> 按数据截止日降序 · 本机离线入口</p>
    <p class="hint">手动更新：重建对应报告后运行 <code>make dashboards-index</code>；各看板命令见 <a href="README.md">dashboards/README.md</a>。日报当前暂停发布。</p>
    <section class="grid" aria-label="看板列表">
      {cards}
    </section>
    <details class="manual">
      <summary>手动更新命令</summary>
      <p>静态页不执行 shell；在终端运行对应命令后，再执行 <code>make dashboards-index</code> 刷新本页。也可以直接告诉我更新哪个看板。</p>
      <div class="table-wrap"><table><tbody>{manual_rows}</tbody></table></div>
    </details>
    <footer><span>本地目录 · 不上传报告与行情快照</span><span>目录刷新 {escape(now)}</span></footer>
  </main>
</body>
</html>
'''


def catalog_entries():
    entries = [
        daily_entry(),
        holdings_entry(),
        az_position_entry(),
        csi500_entry(),
        etf_volume_entry(),
        basket_entry(),
        ic500_entry(),
        ashape_entry(),
        new_energy_entry(),
        etf_risk_calculator_entry(),
    ]
    entries.sort(key=lambda entry: (data_date_key(entry.get("data_date")), entry.get("updated_at", 0)), reverse=True)
    return entries


def verify_etf(version, entries=None):
    entries = entries or catalog_entries()
    entry = next(item for item in entries if item["id"] == "etf-volume-watch")
    html = CATALOG.read_text(encoding="utf-8")
    ids = re.findall(r'<article class="dashboard-card" id="([^"]+)"', html)
    if ids != [item["id"] for item in entries] or card(entry) not in html:
        raise ValueError("Dashboard ordering or ETF card mismatch")
    href = re.search(r'id="etf-volume-watch">.*?class="open-link" href="([^"]+)"', html, re.S)
    report = version / "etf_volume_watch.html"
    if not href or (CATALOG.parent / href[1]).resolve(strict=True) != report:
        raise ValueError("ETF catalog link mismatch")
    return {"catalog_sha256": sha256(CATALOG), "report_sha256": sha256(report)}


def refresh(version=None):
    with Path(__file__).open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        entries = catalog_entries()
        if version and etf_volume_entry()["report"] != version / "etf_volume_watch.html":
            raise ValueError("ETF publication changed")
        temporary = CATALOG.with_suffix(f".{uuid4().hex}.tmp")
        try:
            temporary.write_text(render(entries), encoding="utf-8")
            os.replace(temporary, CATALOG)
        finally:
            temporary.unlink(missing_ok=True)
        if version:
            return verify_etf(version, entries)
        return entries


def main() -> None:
    entries = refresh()
    print(f"Updated {CATALOG.relative_to(ROOT)} ({len(entries)} dashboards)")
    for entry in entries:
        state = "available" if entry["report"] and entry["report"].is_file() else "unavailable"
        print(f"- {entry['id']}: {state}, data through {format_date(entry['data_date'])}")


if __name__ == "__main__":
    main()
