"""SSE fund announcement index collection."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urljoin

import requests

from .http import decode_json_capture, fetch_http

SSE_INDEX = "https://query.sse.com.cn/commonQuery.do"
SSE_REFERER = "https://www.sse.com.cn/disclosure/fund/announcement/index.shtml"
SSE_PAGE_SIZE = 100
MAX_SSE_PAGES = 20


def sse_payload(page: int, code: str, start: str, end: str) -> dict:
    return {"isPagination": "true", "pageHelp.pageSize": SSE_PAGE_SIZE,
            "pageHelp.pageNo": page, "pageHelp.beginPage": page,
            "pageHelp.cacheSize": 1, "pageHelp.endPage": page,
            "type": "inParams", "sqlId": "COMMON_PL_JJXX_JJGG_NEW_L",
            "TITLE": "", "BULLETIN_TYPE": "", "SECURITY_CODE": code,
            "START_DATE": start, "END_DATE": end, "DATE_DESC": "1"}


def sse_index(out: Path, session: requests.Session, ledger: dict,
              code: str, start: str, end: str, interval: float, *, fetch=fetch_http):
    pages = []
    for page in range(1, MAX_SSE_PAGES + 1):
        key = f"sse.index.{code}.{page}"
        data = sse_payload(page, code, start, end)
        record = fetch(out, session, ledger, key, "GET", SSE_INDEX,
                       data=data,
                       headers={"Referer": SSE_REFERER, "User-Agent": "Mozilla/5.0"},
                       interval=interval)
        body = None
        if record.get("status") == "OK":
            try:
                body = decode_json_capture(out, record)
            except (ValueError, TypeError):
                body = None
        pages.append({"request": data, "body": body, "record": record})
        if body is None:
            break
        info = body.get("pageHelp") or {}
        if int(info.get("pageNo", 0)) >= int(info.get("pageCount", 0)):
            break
    if not pages:
        return [], pages, "NO_PAGES"
    records = []
    for item in pages:
        body = item["body"]
        if body is None:
            return [], pages, "PAGE_INCOMPLETE"
        rows = (body.get("pageHelp") or {}).get("data") or []
        if not isinstance(rows, list):
            return [], pages, "PAGE_INVALID"
        records.extend(rows)
    first = pages[0]["body"].get("pageHelp") or {}
    total = first.get("total")
    expected_page_count = max(1, int(first.get("pageCount", 0)))
    if (not isinstance(total, int) or total != len(records)
            or len({(row.get("SSEDATE"), row.get("TITLE"), row.get("URL")) for row in records}) != len(records)
            or any(row.get("SECURITY_CODE") != code for row in records)
            or any(int((item["body"].get("pageHelp") or {}).get("pageNo", 0)) != number
                   for number, item in enumerate(pages, 1))
            or any((item["body"].get("pageHelp") or {}).get("total") != total
                   or max(1, int((item["body"].get("pageHelp") or {}).get("pageCount", 0))) != len(pages)
                   for item in pages)
            or expected_page_count != len(pages)):
        return [], pages, "INDEX_VALIDATION_FAILED"
    compact = [{
        "id": row["URL"],
        "title": row.get("TITLE", ""),
        "date": row.get("SSEDATE"),
        "url": urljoin(SSE_REFERER, row["URL"]),
        "source_kind": row.get("ORG_BULLETIN_TYPE_DESC"),
    } for row in records]
    return compact, pages, None


__all__ = [
    "MAX_SSE_PAGES",
    "SSE_INDEX",
    "SSE_PAGE_SIZE",
    "SSE_REFERER",
    "sse_index",
    "sse_payload",
]
