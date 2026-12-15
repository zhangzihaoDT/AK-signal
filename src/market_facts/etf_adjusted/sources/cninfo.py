"""CNINFO fund identity, announcement-index and document collection."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
from urllib.parse import urljoin

import requests

from ..io import read_json, sha256
from .http import CN_HEADERS, HEADERS, decode_json_capture, fetch_http
from .pdf import extract_pdf_text

CNINFO_IDENTITY = "https://www.cninfo.com.cn/new/information/topSearch/query"
CNINFO_INDEX = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
STATIC = "https://static.cninfo.com.cn/"
PAGE_SIZE = 30
MAX_CN_PAGES = 40


def cninfo_identity(out: Path, session: requests.Session, ledger: dict,
                    code: str, interval: float, *, fetch=fetch_http):
    record = fetch(out, session, ledger, f"cn.identity.{code}", "POST",
                   CNINFO_IDENTITY, data={"keyWord": code, "maxNum": 10},
                   headers=CN_HEADERS, interval=interval)
    if record.get("status") != "OK":
        return None, record, "IDENTITY_HTTP_FAILED"
    try:
        rows = decode_json_capture(out, record)
    except (ValueError, TypeError):
        return None, record, "IDENTITY_INVALID_JSON"
    if not isinstance(rows, list):
        return None, record, "IDENTITY_INVALID_PAYLOAD"
    hits = [row for row in rows if row.get("code") == code
            and row.get("type") == "fund" and row.get("category") == "ETF"
            and row.get("orgId")]
    if len(hits) != 1:
        return None, record, f"IDENTITY_HITS_{len(hits)}"
    return hits[0]["orgId"], record, None


def notice_date_from_url(url: str) -> str | None:
    match = re.search(r"/(20\d\d-\d\d-\d\d)/", url or "")
    return match.group(1) if match else None


def cninfo_page_payload(page: int, code: str, org_id: str, start: str, end: str) -> dict:
    return {"pageNum": page, "pageSize": PAGE_SIZE, "column": "fund",
            "tabName": "fulltext", "seDate": f"{start}~{end}",
            "isHLtitle": "false", "stock": f"{code},{org_id}"}


def cninfo_index(out: Path, session: requests.Session, ledger: dict,
                 code: str, org_id: str, start: str, end: str,
                 interval: float, *, fetch=fetch_http) -> tuple[list[dict], list[dict], str | None]:
    pages = []
    for page in range(1, MAX_CN_PAGES + 1):
        key = f"cn.index.{code}.{page}"
        data = cninfo_page_payload(page, code, org_id, start, end)
        record = fetch(out, session, ledger, key, "POST", CNINFO_INDEX,
                       data=data, headers=CN_HEADERS, interval=interval)
        body = None
        if record.get("status") == "OK":
            try:
                body = decode_json_capture(out, record)
            except (ValueError, TypeError):
                body = None
        pages.append({"request": data, "body": body, "record": record})
        if body is None:
            break
        if not body.get("hasMore"):
            break
    if not pages:
        return [], pages, "NO_PAGES"
    records = []
    for item in pages:
        body = item["body"]
        if body is None:
            return [], pages, "PAGE_INCOMPLETE"
        rows = body.get("announcements") or []
        if not isinstance(rows, list):
            return [], pages, "PAGE_INVALID"
        records.extend(rows)
    total = pages[0]["body"].get("totalAnnouncement")
    if (not isinstance(total, int) or total != len(records)
            or len({row.get("announcementId") for row in records}) != len(records)
            or any(row.get("secCode") != code for row in records)
            or any(item["body"].get("totalAnnouncement") != total
                   or item["body"].get("hasMore") is not (number < len(pages))
                   for number, item in enumerate(pages, 1))
            or any(item["request"]["pageNum"] != number
                   for number, item in enumerate(pages, 1))
            or pages[-1]["body"].get("hasMore") is not False):
        return [], pages, "INDEX_VALIDATION_FAILED"
    compact = [{
        "id": row["announcementId"],
        "title": row.get("announcementTitle", ""),
        "date": notice_date_from_url(row.get("adjunctUrl", "")),
        "url": urljoin(STATIC, row.get("adjunctUrl", "")),
        "source_kind": None,
    } for row in records]
    return compact, pages, None


def fetch_document(out: Path, session: requests.Session, ledger: dict,
                   symbol: str, candidate: dict, interval: float) -> dict:
    code = symbol.split(".")[0]
    key = f"doc.{code}.{hashlib.sha1(candidate['url'].encode()).hexdigest()[:16]}"
    record = fetch_http(out, session, ledger, key, "GET", candidate["url"],
                        headers=HEADERS, interval=interval, suffix=".pdf")
    result = {**candidate, "document": None, "sha256": None,
              "text_path": None, "text_sha256": None}
    if record.get("status") != "OK":
        result["document_error"] = record.get("http_status")
        return result
    document = out / record["response"]
    result.update(document=str(document), sha256=record["sha256"])
    text = extract_pdf_text(document)
    if text:
        text_path = document.with_suffix(document.suffix + ".txt")
        text_path.write_text(text, encoding="utf-8")
        result.update(text_path=str(text_path), text_sha256=sha256(text_path))
    return result


__all__ = [
    "CNINFO_IDENTITY",
    "CNINFO_INDEX",
    "MAX_CN_PAGES",
    "PAGE_SIZE",
    "STATIC",
    "cninfo_identity",
    "cninfo_index",
    "cninfo_page_payload",
    "fetch_document",
    "notice_date_from_url",
]
