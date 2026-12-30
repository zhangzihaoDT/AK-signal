"""Server-rendered HTML for the AKsignal V2.1 local web app."""
from __future__ import annotations

from html import escape
from typing import Any
from urllib.parse import quote

STATUS_META = {
    "FRESH": ("最新", "fresh", "产物数据日与最近完整交易日一致"),
    "FIXED_SNAPSHOT": ("固定快照", "fixed", "固定研究快照，不按交易日滚动"),
    "MANUAL_INPUT_PENDING": ("待人工输入", "pending", "人工输入仍停留在旧交易日"),
    "STALE_PRODUCT": ("产物待更新", "stale", "上游数据已更新，但产品产物尚未重新生成"),
    "STALE_DATA_ASSET": ("资产待更新", "stale", "依赖的数据资产落后于最近完整交易日"),
    "UNKNOWN": ("无法核验", "unknown", "缺少或无法读取声明的真实证据"),
}

POLICY_LABELS = {
    "scheduled_daily": "DSH 定时生产",
    "on_demand": "按需生成",
    "fixed_snapshot": "固定快照",
}

REASON_LABELS = {
    "source_date_older_than_reference": "依赖的数据资产落后于最近完整交易日",
    "product_date_older_than_source": "上游数据资产已更新，产品尚未重建",
    "manual_input_older_than_reference": "人工输入（持仓 / 估值）尚未更新到最近完整交易日",
    "data_date_unavailable": "无法从声明的证据读取数据日",
    "source_date_unavailable": "无法读取上游资产的数据日",
    "calendar_unavailable": "交易日历不可用",
    "artifact_missing": "未找到登记的产品产物",
    "artifact_unverifiable": "产物无法通过校验",
    "data_date_ahead_of_reference": "数据日晚于最近完整交易日",
    "source_date_ahead_of_reference": "上游资产数据日晚于最近完整交易日",
    "product_date_ahead_of_source": "产品数据日晚于上游资产",
}

FAVICON = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E"
    "%3Crect width='64' height='64' rx='12' fill='%23174A7C'/%3E"
    "%3Cpath d='M8 46 20 16 32 46 M12 36H28 M39 16V46 M55 16 39 31 55 46' fill='none' "
    "stroke='white' stroke-width='4.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E"
)

STYLE = """
:root { color-scheme: light; --blue:#174A7C; --deep:#06213D; --cyan:#7ECDEB; --cream:#FFF9EF;
  --gold:#D79A36; --text:#1F2D3D; --muted:#6B7C8F; --line:#DDE8ED; --bg:#F7FBFD; }
* { box-sizing: border-box; }
body { margin:0; background:linear-gradient(150deg,#F4FAFD 0%,var(--cream) 78%); color:var(--text);
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB",sans-serif; }
.page { width:min(1180px, calc(100% - 40px)); margin:0 auto; padding:40px 0 34px; }
header { display:flex; justify-content:space-between; align-items:flex-start; gap:24px; }
.eyebrow { color:var(--blue); font-size:12px; font-weight:750; letter-spacing:.12em; text-transform:uppercase; }
h1 { margin:9px 0 8px; color:var(--deep); font-size:clamp(32px, 5vw, 46px); letter-spacing:-.04em; line-height:1.1; }
.intro { max-width:680px; margin:0; color:var(--muted); font-size:15px; line-height:1.7; }
.brand { flex:none; width:46px; height:46px; display:grid; place-items:center; border:1px solid #C8DFEB;
  border-radius:15px 12px 16px 11px; background:#FFF; color:var(--blue); font-size:13px; font-weight:800;
  box-shadow:2px 3px 0 #DDEFF8; transform:rotate(-3deg); }
.summary { display:flex; flex-wrap:wrap; align-items:baseline; gap:8px 14px; margin:28px 0 10px;
  color:var(--muted); font-size:13px; }
.summary strong { color:var(--blue); font-size:19px; }
.summary .dot { width:5px; height:5px; border-radius:50%; background:var(--gold); align-self:center; }
.legend { display:flex; flex-wrap:wrap; gap:8px; margin:0 0 20px; font-size:11px; color:var(--muted); }
.chip { padding:3px 9px; border-radius:99px; font-size:11px; font-weight:650; }
.fresh { background:#E7F4EC; color:#2F6B4A; } .fixed { background:#EAF3F8; color:#245B7A; }
.pending { background:#FFF3E5; color:#8A5B20; } .stale { background:#FDECEA; color:#9B3B32; }
.unknown { background:#F1F3F5; color:#6F7C89; }
.grid { display:grid; grid-template-columns:repeat(3, minmax(0, 1fr)); gap:18px; }
.card { display:flex; flex-direction:column; border:1px solid var(--line); border-radius:16px; background:#FFF;
  padding:18px 19px 16px; box-shadow:0 12px 30px #174A7C0D; transition:transform .18s ease, box-shadow .18s ease; }
.card:hover { transform:translateY(-3px); box-shadow:0 16px 34px #174A7C17; }
.card-head { display:flex; justify-content:space-between; align-items:center; gap:10px; }
.kind { color:var(--blue); font-size:11px; font-weight:700; letter-spacing:.04em; }
.card h2 { margin:12px 0 3px; color:var(--deep); font-size:21px; letter-spacing:-.02em; }
.subtitle { margin:0; color:var(--blue); font-size:13px; font-weight:600; }
.description { margin:12px 0 12px; color:var(--muted); font-size:13px; line-height:1.65; }
.facts { display:grid; grid-template-columns:repeat(3, minmax(0, 1fr)); gap:6px; margin:0; padding:11px 0 3px;
  border-top:1px solid #EDF1F3; }
.facts dt { color:var(--muted); font-size:10px; letter-spacing:.04em; }
.facts dd { margin:3px 0 0; color:var(--text); font-size:12px; font-weight:650; font-variant-numeric:tabular-nums; }
.reason { margin:9px 0 0; color:#9B3B32; font-size:11px; line-height:1.5; word-break:break-word; }
.progress { margin:9px 0 0; padding:8px 10px; border-radius:8px; background:#F2F8FC;
  color:var(--blue); font-size:11px; line-height:1.6; word-break:break-word; }
.actions { display:flex; align-items:center; gap:10px; margin-top:auto; padding-top:15px; }
a.primary { display:inline-flex; align-items:center; gap:8px; min-height:36px; padding:0 14px; border-radius:9px;
  background:var(--blue); color:#FFF; font-size:12px; font-weight:700; text-decoration:none; }
a.primary:hover { background:var(--deep); }
a.primary:focus-visible, a.secondary:focus-visible { outline:3px solid var(--cyan); outline-offset:3px; }
a.secondary { color:var(--blue); font-size:11px; text-decoration:none; border-bottom:1px solid #B9D9E8; }
.disabled { display:inline-flex; align-items:center; min-height:36px; padding:0 14px; border-radius:9px;
  background:#E8EDF1; color:#7A8792; font-size:12px; font-weight:650; }
.note { margin:10px 0 0; color:var(--muted); font-size:10px; line-height:1.55; }
.panel { margin-top:24px; border:1px solid var(--line); border-radius:14px; background:#FFF; padding:13px 18px; }
.panel summary { cursor:pointer; color:var(--blue); font-size:12px; font-weight:750; }
.panel p { color:var(--muted); font-size:12px; line-height:1.7; }
.panel table { width:100%; border-collapse:collapse; font-size:12px; }
.panel td { padding:7px 8px; border-top:1px solid #EDF1F3; vertical-align:top; color:var(--muted); }
.panel td:first-child { width:240px; white-space:nowrap; }
code { padding:2px 6px; border-radius:4px; background:#F4F8FB; border:1px solid #E1E8EC; color:var(--blue); font-size:11px; }
footer { display:flex; justify-content:space-between; gap:16px; margin-top:24px; padding-top:14px;
  border-top:1px solid var(--line); color:var(--muted); font-size:11px; }
.error-page { max-width:640px; }
.error-page h1 { font-size:32px; }
.error-page a { color:var(--blue); }
@media (max-width:1040px) { .grid { grid-template-columns:repeat(2, minmax(0, 1fr)); } }
@media (max-width:720px) { .page { width:min(100% - 24px, 560px); padding-top:26px; }
  .grid { grid-template-columns:1fr; gap:14px; } .panel td:first-child { width:auto; white-space:normal; } }
@media (prefers-reduced-motion:reduce) { * { transition-duration:.01ms !important; } }
"""


def _e(value: Any) -> str:
    return escape("" if value is None else str(value), quote=True)


def _time(value: Any) -> str:
    """Render an ISO timestamp as local ``YYYY-MM-DD HH:MM`` for display."""
    text = "" if value is None else str(value)
    return text[:16].replace("T", " ") if text else "—"


def _head(title: str) -> str:
    return (
        "<!doctype html>\n<html lang=\"zh-CN\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        "<meta name=\"color-scheme\" content=\"light\">\n"
        f"<title>{_e(title)}</title>\n"
        f"<link rel=\"icon\" href=\"{FAVICON}\">\n"
        f"<style>{STYLE}</style>\n</head>\n<body>\n<main class=\"page\">\n"
    )


def _badge(status: str) -> str:
    label, css, description = STATUS_META.get(status, STATUS_META["UNKNOWN"])
    return (
        f'<span class="chip {css}" title="{_e(description)}">'
        f"{_e(label)} <span aria-hidden=\"true\">·</span> {_e(status)}</span>"
    )


def _card(item: dict[str, Any]) -> str:
    pid = str(item["id"])
    url = f"/products/{quote(pid, safe='-_.~')}/"
    api = f"/api/products/{quote(pid, safe='-_.~')}"
    status = str(item.get("freshness_status") or "UNKNOWN")
    if item.get("artifact"):
        action = f'<a class="primary" href="{url}">打开看板 <span aria-hidden="true">↗</span></a>'
    elif item.get("artifact_error"):
        action = '<span class="disabled">产物校验失败</span>'
    else:
        action = '<span class="disabled">产物缺失</span>'
    reason = ""
    reason_value = item.get("reason")
    detail = item.get("artifact_error") or (
        "" if status in ("FRESH", "FIXED_SNAPSHOT")
        else REASON_LABELS.get(str(reason_value), reason_value)
    )
    if detail:
        reason = f'<p class="reason">{_e(detail)}</p>'
    progress = item.get("progress_label")
    progress_html = f'<p class="progress">{_e(progress)}</p>' if progress else ""
    anchor_url = item.get("anchor_close_url")
    anchor_link = (
        f'<a class="secondary" href="{_e(anchor_url)}">锚定校验看板</a>'
        if anchor_url else ""
    )
    note = item.get("limitation") or ""
    note_html = f'<p class="note">{_e(note)}</p>' if note else ""
    return (
        f'<article class="card" id="{_e(pid)}">'
        '<div class="card-head">'
        f'<span class="kind">{_e(item.get("kind", ""))} · {_e(POLICY_LABELS.get(str(item.get("update_policy")), str(item.get("update_policy", ""))))}</span>'
        f"{_badge(status)}</div>"
        f"<h2>{_e(item.get('name'))}</h2>"
        f'<p class="subtitle">{_e(item.get("subtitle"))}</p>'
        f'<p class="description">{_e(item.get("description"))}</p>'
        '<dl class="facts">'
        f"<div><dt>数据日</dt><dd>{_e(item.get('data_as_of') or '—')}</dd></div>"
        f"<div><dt>期望交易日</dt><dd>{_e(item.get('expected_as_of') or '—')}</dd></div>"
        f"<div><dt>产物时间</dt><dd>{_e(_time(item.get('artifact_modified_at')))}</dd></div>"
        "</dl>"
        f"{reason}"
        f"{progress_html}"
        f'<div class="actions">{action}'
        f'<a class="secondary" href="{api}">JSON</a>{anchor_link}</div>'
        f"{note_html}</article>"
    )


def render_catalog(snapshot: dict[str, Any]) -> str:
    products = list(snapshot.get("products", []))
    counts = snapshot.get("counts", {})
    total = counts.get("total", len(products))
    fresh = counts.get("fresh", 0)
    expected = snapshot.get("expected_as_of")
    generated = snapshot.get("generated_at", "")
    version = snapshot.get("version", "")
    cards = "".join(_card(item) for item in products)
    legend = "".join(
        f'<span class="chip {css}" title="{_e(description)}">{_e(label)}</span>'
        for label, css, description in STATUS_META.values()
    )
    shown_generated = _time(generated)
    return (
        _head("AKsignal · 研究产品")
        + "<header><div>"
        f'<div class="eyebrow">AKsignal V{_e(version)} · Local research service</div>'
        "<h1>研究产品</h1>"
        '<p class="intro">数据资产与研究产品的本地入口。页面按请求实时读取 Research Product '
        "Registry 与最新产物指针，不依赖静态目录的每日重建。</p></div>"
        '<div class="brand" aria-label="AK">AK</div></header>\n'
        f'<p class="summary"><strong>{int(total):02d}</strong> 个研究产品 '
        f'<span class="dot"></span> 最近完整交易日 <strong>{_e(expected or "不可用")}</strong> '
        f'<span class="dot"></span> <strong>{int(fresh)}</strong> 个最新 '
        f'<span class="dot"></span> 渲染于 {_e(shown_generated)}</p>\n'
        f'<div class="legend">{legend}</div>\n'
        f'<section class="grid" aria-label="研究产品列表">{cards}</section>\n'
        '<details class="panel"><summary>本地接口与运行方式</summary>'
        "<table><tbody>"
        "<tr><td><code>GET /</code></td><td>研究产品目录，每次请求实时计算</td></tr>"
        "<tr><td><code>GET /api/products</code></td><td>全部产品与新鲜度 JSON</td></tr>"
        "<tr><td><code>GET /api/products/&lt;id&gt;</code></td><td>单个产品的定义与依赖</td></tr>"
        "<tr><td><code>GET /products/&lt;id&gt;/</code></td><td>Registry 登记的产品报告及其同目录文件</td></tr>"
        "<tr><td><code>GET /api/health</code></td><td>服务健康与产品计数</td></tr>"
        "</tbody></table>"
        "<p>数据生产由 DSH 调度，服务生命周期由 svc 管理（<code>svc up aksignal</code> / "
        "<code>svc restart aksignal</code>）。本服务只读：不采集数据、不写入数据资产、"
        "不切换产物指针，也不接受表单提交。</p></details>\n"
        f'<footer><span>AKsignal V{_e(version)} · Local Research Service · '
        "只读 · 默认仅监听本机回环地址</span>"
        f"<span>渲染于 {_e(shown_generated)}</span></footer>\n"
        "</main>\n</body>\n</html>\n"
    )


def render_message(title: str, message: str, *, with_home_link: bool = True) -> str:
    link = '<p><a href="/">返回研究产品</a></p>' if with_home_link else ""
    return (
        _head(f"AKsignal · {title}")
        + '<div class="error-page">'
        f'<div class="eyebrow">AKsignal V2.1</div><h1>{_e(title)}</h1>'
        f"<p class=\"intro\">{_e(message)}</p>{link}</div></main>\n</body>\n</html>\n"
    )
