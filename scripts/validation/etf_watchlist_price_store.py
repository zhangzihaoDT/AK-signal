"""P3.3-A watchlist adjusted price store V1.0.

Shadow research pipeline for the frozen 75万手 ETF cohort. It freezes identity
and listing evidence, captures Tencent raw day bars, records official issuer
disclosures, computes independently anchored adjusted closes, and writes a
candidate manifest plus an acceptance receipt.  It never mutates the production
ETF route, the V1.0 archive, or the HPR formula.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.parse import urljoin
from uuid import uuid4

import requests

from scripts.validation import etf_adjustment_engine as engine
from scripts.validation.etf_watchlist_evidence import (
    DisclosureArchive, checked_archive, disclosure_window, require_ledger_match,
    suspension_fact, suspension_status,
)
from scripts.validation.validate_tencent_adjustment import response_rows as tencent_response_rows
from scripts.validation.validate_tencent_etf import closes, read_json, verify
from src.market_facts.etf_adjusted_build import write_csv
from src.market_facts.etf_watchlist import (
    ACTION_TITLE, TICK, WATCHLIST_STATUS,
    choose_split_effective, classify_original_gap, compare_metric_to_input,
    digest, freeze_watchlist, metric_snapshot, parse_cash_terms,
    parse_split_terms, read_json as read_watch_json,
)

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data/audits/etf_watchlist_price_store/v1.0/20261127-750k"
CANDIDATE = ROOT / "data/sources/etf_adjusted/v1.1/watchlist/20261127-750k/p33a-watchlist-750k"
ROSTER_DIR = ROOT / "data/reference/etf_universe/20261127"
ROSTER = ROSTER_DIR / "roster.csv"
ROSTER_MANIFEST = ROSTER_DIR / "manifest.json"
SSE_LISTING = ROOT / "data/audits/etf_adjusted_backfill/listing_evidence_sse_official.csv"
V01 = ROOT / "data/audits/etf_corporate_actions/v0.1/20261130"
V10 = ROOT / "data/sources/etf_adjusted/v1.0/20261130"
PILOT = ROOT / "data/sources/etf_adjusted/v1.1/pilot/20261130/pr2-e2b8029"
BACKFILL = ROOT / "data/sources/etf_adjusted/v1.1/backfill/20261127/p33-official-01"
PDF_TEXT = ROOT / "scripts/validation/pdf_text.swift"

TENCENT = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
CNINFO_IDENTITY = "https://www.cninfo.com.cn/new/information/topSearch/query"
CNINFO_INDEX = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
STATIC = "https://static.cninfo.com.cn/"
SSE_INDEX = "https://query.sse.com.cn/commonQuery.do"
SSE_REFERER = "https://www.sse.com.cn/disclosure/fund/announcement/index.shtml"
HEADERS = {"User-Agent": "Mozilla/5.0"}
CN_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Origin": "https://www.cninfo.com.cn",
    "Referer": "https://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure/list/search",
    "X-Requested-With": "XMLHttpRequest",
}
PAGE_SIZE = 30
SSE_PAGE_SIZE = 100
MAX_CN_PAGES = 40
MAX_SSE_PAGES = 20
POLICY_TITLE = re.compile(
    r"调整收益分配|收益分配原则|收益分配数额的确定原则|修订|修改|更新招募|"
    r"招募说明书|基金合同|托管协议|产品资料概要|折算与变更登记部分内容"
)


def is_action_candidate(title: str, source_kind: str | None = None) -> bool:
    """Exclude policy/contract amendments that mention distribution or splits."""
    if POLICY_TITLE.search(title or ""):
        return False
    return bool(ACTION_TITLE.search(title or "")) or source_kind in {
        "收益分配", "份额折算", "份额拆分"
    }


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path: Path, value) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False
    ) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def rel(path: Path, base: Path) -> str:
    return str(Path(path).resolve().relative_to(Path(base).resolve()))


def archive_contract(out: Path) -> dict:
    path = out / "archive_contract.json"
    return read_json(path) if path.exists() else {}


def load_watchlist(out: Path) -> dict:
    contract = archive_contract(out)
    manifest_path = checked_archive(
        out, "watchlist_manifest.json",
        contract.get(
            "watchlist_manifest_sha256",
            "978cca2b3e12bba4c25fea8eea117f4f1e7f9d66ac54f779d2b0691a06de5e07",
        ),
    )
    manifest = read_watch_json(manifest_path)
    csv_path = out / manifest["metrics_file"]
    verify(csv_path, manifest["metrics_sha256"])
    records = manifest["records"]
    expected_count = contract.get("watchlist_count", 258)
    if (len(records) != expected_count or len({row["code"] for row in records}) != expected_count
            or any(row["identity_status"] != "VERIFIED" for row in records)):
        raise ValueError("frozen watchlist denominator changed")
    return manifest


def prepared(out: Path) -> dict:
    return load_watchlist(out)


# ---------------------------------------------------------------------------
# Tencent raw day capture
# ---------------------------------------------------------------------------

def tx_symbol(symbol: str) -> str:
    code, market = symbol.split(".")
    if len(code) != 6 or not code.isdigit() or market not in {"SH", "SZ"}:
        raise ValueError(f"invalid provider symbol: {symbol}")
    return market.lower() + code


def decode_tencent(body: str, symbol: str) -> dict:
    text = body.strip()
    if "=" in text:
        text = text.split("=", 1)[1].strip().rstrip(";")
    envelope = json.loads(text)
    if envelope.get("code") != 0:
        raise ValueError(f"Tencent response code {envelope.get('code')!r}")
    payload = envelope.get("data", {}).get(symbol)
    if not isinstance(payload, dict):
        raise ValueError("Tencent payload missing symbol")
    fields = {key: value for key, value in payload.items()
              if isinstance(value, list) and key in {"day", "qfqday", "hfqday"}}
    if not fields:
        raise ValueError("Tencent payload has no price field")
    return fields


def tencent_params(symbol: str, mode: str, start: str, end: str) -> dict:
    adjustment = {"raw": "", "qfq": "qfq"}[mode]
    tx = tx_symbol(symbol)
    return {
        "_var": "kline_day" + adjustment,
        "param": f"{tx},day,{start},{end},640,{adjustment}",
    }


def price_attempt_ok(attempt: dict) -> bool:
    return attempt.get("status") == "OK" and attempt.get("http_status") == 200


def fetch_tencent(out: Path, session: requests.Session, ledger: dict, symbol: str,
                  mode: str, start: str, end: str, interval: float,
                  attempts: int = 3) -> tuple[dict | None, dict]:
    key = f"{symbol}.{mode}"
    params = tencent_params(symbol, mode, start, end)
    history = ledger.setdefault(key, [])
    if history and price_attempt_ok(history[-1]):
        saved = history[-1]
        if saved.get("params") != params:
            raise ValueError(f"cached Tencent request changed: {key}")
        verify(out / saved["response"], saved["sha256"])
        return decode_tencent((out / saved["response"]).read_text(), tx_symbol(symbol)), saved
    last_error = None
    for retry in range(attempts):
        if retry:
            time.sleep(2 ** retry)
        started = time.monotonic()
        record = {"params": params, "started_at": utc_now(),
                  "http_status": None, "status": "ERROR"}
        try:
            response = session.get(TENCENT, params=params, timeout=(5, 20))
            record.update(http_status=response.status_code,
                          elapsed_seconds=round(time.monotonic() - started, 3))
            path = out / "prices/raw" / f"{key}.{uuid4().hex}.txt"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(response.content)
            record.update(response=rel(path, out), sha256=sha(path), bytes=len(response.content))
            if response.status_code in {403, 429}:
                record["retry_after"] = response.headers.get("Retry-After")
            fields = decode_tencent(response.text, tx_symbol(symbol))
            record["fields"] = {name: len(rows) for name, rows in fields.items()}
            if response.ok:
                record["status"] = "OK"
                history.append(record)
                write_json(out / "prices/transport.json", ledger)
                time.sleep(interval)
                return fields, record
            last_error = f"HTTP_{response.status_code}"
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            record["error_type"] = type(exc).__name__
            if isinstance(exc, ValueError):
                record["error"] = str(exc)[:200]
            last_error = type(exc).__name__
        record["elapsed_seconds"] = round(time.monotonic() - started, 3)
        history.append(record)
        write_json(out / "prices/transport.json", ledger)
        time.sleep(interval)
    raise ValueError(f"Tencent request failed for {key}: {last_error}")


def rows_to_closes(rows, start: str, end: str) -> dict[str, Decimal]:
    result: dict[str, Decimal] = {}
    for row in rows:
        if not isinstance(row, list) or len(row) < 6:
            raise ValueError("invalid Tencent price row")
        day = row[0]
        if not isinstance(day, str):
            raise ValueError("invalid Tencent date")
        if day < start or day > end:
            continue
        close = Decimal(str(row[2]))
        if not close.is_finite() or close <= 0:
            raise ValueError(f"invalid Tencent close on {day}")
        if day in result:
            raise ValueError(f"duplicate Tencent close on {day}")
        result[day] = close
    return result


def read_tencent_capture(out: Path, ledger: dict, symbol: str, mode: str,
                         start: str, end: str):
    key = f"{symbol}.{mode}"
    attempt = ledger.get(key, [])
    if not attempt or not price_attempt_ok(attempt[-1]):
        raise ValueError(f"unavailable Tencent capture: {key}")
    saved = attempt[-1]
    response = checked_archive(out, saved["response"], saved["sha256"])
    fields = decode_tencent(response.read_text(), tx_symbol(symbol))
    if mode == "raw":
        if "day" not in fields:
            raise ValueError(f"raw day field missing: {symbol}")
        field = "day"
        explicit = False
    else:
        if "qfqday" in fields:
            field = "qfqday"
            explicit = True
        elif "day" in fields:
            field = "day"
            explicit = False
        else:
            raise ValueError(f"qfq day field missing: {symbol}")
    prices = rows_to_closes(fields[field], start, end)
    if not prices:
        raise ValueError(f"empty Tencent series: {key}")
    return prices, {
        "key": key,
        "field": field,
        "explicit_qfq": explicit,
        "request": saved.get("params"),
        "response": saved["response"],
        "sha256": saved["sha256"],
        "fields": saved.get("fields", {}),
        "rows_in_file": len(fields[field]),
    }


def collect_prices(out: Path, target: str, interval: float, limit: int | None) -> None:
    manifest = load_watchlist(out)
    start = manifest["window_start"]
    ledger_path = out / "prices/transport.json"
    ledger = read_json(ledger_path) if ledger_path.exists() else {}
    with requests.Session() as session:
        for number, row in enumerate(manifest["records"], 1):
            if limit is not None and number > limit:
                break
            symbol = row["provider_symbol"]
            for mode in ("raw", "qfq"):
                try:
                    fetch_tencent(out, session, ledger, symbol, mode, start, target, interval)
                except ValueError as exc:
                    print(f"{symbol} {mode} ERROR {exc}", flush=True)
            if number % 10 == 0 or number == len(manifest["records"]):
                print(f"prices {number}/{len(manifest['records'])}", flush=True)
    print(json.dumps({"price_requests": len(ledger),
                      "ok": sum(price_attempt_ok(rows[-1]) for rows in ledger.values() if rows)},
                     ensure_ascii=False))


# ---------------------------------------------------------------------------
# Official disclosure collection
# ---------------------------------------------------------------------------

def fetch_http(out: Path, session: requests.Session, ledger: dict, key: str,
               method: str, url: str, *, data=None, headers=None,
               interval: float, attempts: int = 3, suffix: str = ".bin") -> dict:
    history = ledger.setdefault(key, [])
    if history and history[-1].get("status") == "OK":
        saved = history[-1]
        if (saved.get("url"), saved.get("data")) != (url, data):
            raise ValueError(f"cached request changed: {key}")
        verify(out / saved["response"], saved["sha256"])
        return saved
    for retry in range(attempts):
        if retry:
            time.sleep(2 ** retry)
        started = time.monotonic()
        record = {"url": url, "data": data, "started_at": utc_now(),
                  "http_status": None, "status": "ERROR"}
        try:
            kwargs = {"params" if method == "GET" else "data": data}
            response = session.request(method, url, headers=headers,
                                       timeout=(5, 20), **kwargs)
            record.update(http_status=response.status_code,
                          elapsed_seconds=round(time.monotonic() - started, 3))
            path = out / "actions/raw" / f"{key}.{uuid4().hex}{suffix}"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(response.content)
            record.update(response=rel(path, out), sha256=sha(path), bytes=len(response.content))
            if response.ok:
                record["status"] = "OK"
            if response.status_code in {403, 429}:
                record["retry_after"] = response.headers.get("Retry-After")
        except requests.RequestException as exc:
            record["error_type"] = type(exc).__name__
        record["elapsed_seconds"] = round(time.monotonic() - started, 3)
        history.append(record)
        write_json(out / "actions/transport.json", ledger)
        time.sleep(interval)
        if record.get("status") == "OK":
            return record
    return history[-1]


def decode_json_capture(out: Path, record: dict):
    verify(out / record["response"], record["sha256"])
    return read_json(out / record["response"])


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


def reused_event_index() -> tuple[dict, dict[str, dict]]:
    """Load and verify V0.1 event facts for the overlap watchlist symbols."""
    events = read_json(V01 / "events.json")
    by_url = {}
    for event in events:
        document = Path(event["document"])
        if not document.exists():
            continue
        verify(document, event["sha256"])
        text = None
        for candidate in (document.with_suffix(".bin.txt"),
                          document.with_suffix(".pdf.txt"),
                          Path(str(document) + ".txt")):
            if candidate.exists():
                text = candidate
                break
        by_url[event["url"]] = {**event, "document": str(document),
                                "text_path": str(text) if text else None,
                                "text_sha256": sha(text) if text else None,
                                "reused": True}
    return {event["symbol"]: event for event in events}, by_url


def extract_pdf_text(pdf: Path) -> str | None:
    if not Path(PDF_TEXT).exists():
        return None
    source = Path(pdf)
    temporary = None
    if source.suffix.lower() != ".pdf":
        temporary = source.with_name(source.name + ".pdf")
        temporary.write_bytes(source.read_bytes())
        source = temporary
    try:
        completed = subprocess.run(
            ["swift", str(PDF_TEXT), str(source)],
            capture_output=True, text=True, timeout=90,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    text = completed.stdout.strip()
    return text if completed.returncode == 0 and text else None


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
        result.update(text_path=str(text_path), text_sha256=sha(text_path))
    return result


def collect_actions(out: Path, target: str, interval: float,
                    limit: int | None) -> None:
    manifest = load_watchlist(out)
    ledger_path = out / "actions/transport.json"
    ledger = read_json(ledger_path) if ledger_path.exists() else {}
    _, reused_by_url = reused_event_index()
    indexes = out / "actions/indexes"
    indexes.mkdir(parents=True, exist_ok=True)
    with requests.Session() as session:
        for number, row in enumerate(manifest["records"], 1):
            if limit is not None and number > limit:
                break
            symbol = row["provider_symbol"]
            code = row["code"]
            path = indexes / f"{symbol}.json"
            coverage_start = max(manifest["window_start"], row["listing_date"])
            query_start = (date.fromisoformat(coverage_start) - timedelta(days=90)).isoformat()
            if path.exists():
                existing = read_json(path)
                if (existing.get("complete")
                        and existing.get("index_query_start") == query_start
                        and all(item.get("text_path") or item.get("document_error")
                                or item.get("reused")
                                for item in existing.get("candidates", []))):
                    continue
            result = {"symbol": symbol, "code": code, "exchange": row["exchange"],
                      "coverage_start": coverage_start, "index_query_start": query_start,
                      "coverage_end": target,
                      "source": None, "complete": False, "pages": [],
                      "announcements": [], "candidates": [], "reasons": []}
            try:
                if row["exchange"] == "SZSE":
                    org_id, identity, reason = cninfo_identity(
                        out, session, ledger, code, interval)
                    result["identity"] = {"org_id": org_id,
                                          "response": identity.get("response"),
                                          "sha256": identity.get("sha256")}
                    if org_id is None:
                        result["reasons"].append(reason)
                    else:
                        result["source"] = "cninfo_identity_bound_fund_disclosure"
                        announcements, pages, reason = cninfo_index(
                            out, session, ledger, code, org_id,
                            query_start, target, interval)
                        result["pages"] = [
                            {"request": item["request"],
                             "response": item["record"].get("response"),
                             "sha256": item["record"].get("sha256"),
                             "status": item["record"].get("status")}
                            for item in pages]
                        if reason:
                            result["reasons"].append(reason)
                        else:
                            result["announcements"] = announcements
                            result["complete"] = True
                else:
                    result["source"] = "sse_fund_disclosure"
                    announcements, pages, reason = sse_index(
                        out, session, ledger, code, query_start, target, interval)
                    result["pages"] = [
                        {"request": item["request"],
                         "response": item["record"].get("response"),
                         "sha256": item["record"].get("sha256"),
                         "status": item["record"].get("status")}
                        for item in pages]
                    if reason:
                        result["reasons"].append(reason)
                    else:
                        result["announcements"] = announcements
                        result["complete"] = True
                if result["complete"]:
                    for hit in result["announcements"]:
                        if not is_action_candidate(hit["title"], hit.get("source_kind")):
                            continue
                        reused = reused_by_url.get(hit["url"])
                        if reused:
                            result["candidates"].append({
                                **hit, "document": reused["document"],
                                "sha256": reused["sha256"],
                                "text_path": reused.get("text_path"),
                                "text_sha256": reused.get("text_sha256"),
                                "reused": True,
                            })
                        else:
                            result["candidates"].append(fetch_document(
                                out, session, ledger, symbol, hit, interval))
            except (ValueError, KeyError, TypeError, requests.RequestException) as exc:
                result["reasons"].append(f"{type(exc).__name__}: {str(exc)[:120]}")
            write_json(path, result)
            if number % 10 == 0 or number == len(manifest["records"]):
                print(f"actions {number}/{len(manifest['records'])}", flush=True)
    print(json.dumps({"action_requests": len(ledger),
                      "ok": sum(row[-1].get("status") == "OK" for row in ledger.values() if row)},
                     ensure_ascii=False))


# ---------------------------------------------------------------------------
# Parse official index into event facts
# ---------------------------------------------------------------------------

def announcement_date(hit: dict) -> str | None:
    if hit.get("date"):
        return hit["date"]
    match = re.search(r"/(20\d\d-\d\d-\d\d)/", hit.get("url", ""))
    return match[1] if match else None


def fact_from_candidate(symbol: str, hit: dict, text: str,
                        sessions: list[str], raw: dict[str, Decimal]) -> tuple[dict | None, str | None]:
    title = hit.get("title", "")
    compact_title = re.sub(r"\s+", "", title)
    is_split = bool(re.search(r"份额.{0,2}(?:折算|拆分|分拆|合并)", compact_title))
    is_cash = bool(re.search(r"分红|收益分配|利润分配", compact_title))
    fact = None
    if is_split:
        terms = parse_split_terms(text)
        if terms is None:
            return None, "SPLIT_TERMS_UNPARSED"
        event_date, ratio_text = terms
        ratio = Decimal(ratio_text)
        chosen = choose_split_effective(raw, sessions, event_date, ratio)
        if chosen is None:
            return None, "SPLIT_EFFECTIVE_SESSION_UNVERIFIED"
        fact = {
            "symbol": symbol, "kind": "split",
            "announcement_date": announcement_date(hit),
            "effective_date": chosen["effective"],
            "source_event_date": event_date,
            "new_to_old_ratio": ratio_text, "cash_per_share": None,
            "source": "fund_manager_official_disclosure",
            "title": title, "url": hit["url"], "document": hit.get("document"),
            "sha256": hit.get("sha256"), "text_sha256": hit.get("text_sha256"),
            "observed_pre_event_ratio": chosen["observed_ratio"],
            "ratio_check": "PRICE_DISCONTINUITY_CONSISTENT",
        }
    if is_cash:
        terms = parse_cash_terms(text)
        if terms is None:
            return None, "CASH_TERMS_UNPARSED"
        effective, amount = terms
        if effective not in sessions:
            return None, "CASH_EX_DATE_NOT_A_SESSION"
        fact = {
            "symbol": symbol, "kind": "cash",
            "announcement_date": announcement_date(hit),
            "effective_date": effective, "source_event_date": effective,
            "cash_per_share": amount, "new_to_old_ratio": None,
            "source": "fund_manager_official_disclosure",
            "title": title, "url": hit["url"], "document": hit.get("document"),
            "sha256": hit.get("sha256"), "text_sha256": hit.get("text_sha256"),
        }
    if fact is None:
        return None, "ACTION_KIND_NOT_RECOGNIZED"
    if fact["effective_date"] not in raw:
        return None, "EVENT_EFFECTIVE_CLOSE_MISSING"
    return fact, None


def build_action_store(out: Path, target: str, *, verified_indexes=None,
                       dispositions=None) -> tuple[list[dict], list[dict]]:
    manifest = load_watchlist(out)
    with (V10 / "sessions.csv").open(newline="") as stream:
        sessions = [row["trade_date"] for row in csv.DictReader(stream)]
    sessions = [day for day in sessions if day <= target]
    _, reused_by_url = reused_event_index()
    events = []
    coverage = []
    for row in manifest["records"]:
        symbol = row["provider_symbol"]
        path = out / "actions/indexes" / f"{symbol}.json"
        if verified_indexes is None and not path.exists():
            coverage.append({
                "symbol": symbol, "code": row["code"], "name": row["master_name"],
                "status": "HISTORY_INCOMPLETE", "history_complete": False,
                "reasons": ["ACTION_INDEX_NOT_COLLECTED"], "events": [],
            })
            continue
        index = read_json(path) if verified_indexes is None else verified_indexes[symbol]
        start = index["coverage_start"]
        end = index["coverage_end"]
        facts = []
        unresolved = list(index.get("reasons", []))
        # Reuse verified V0.1 facts directly.  The fresh index is still checked
        # for completeness; reuse avoids downloading the same issuer PDF again.
        for reused in reused_by_url.values():
            if reused["symbol"] != symbol or reused["effective_date"] > end:
                continue
            facts.append({
                "symbol": symbol, "kind": reused["kind"],
                "announcement_date": reused.get("announcement_date"),
                "effective_date": reused["effective_date"],
                "source_event_date": reused.get("source_event_date", reused["effective_date"]),
                "cash_per_share": reused.get("cash_per_share"),
                "new_to_old_ratio": reused.get("new_to_old_ratio"),
                "source": reused.get("source"),
                "title": reused.get("title", ""),
                "url": reused["url"], "document": reused["document"],
                "sha256": reused["sha256"],
                "text_sha256": reused.get("text_sha256"),
                "joint_order": reused.get("joint_order"),
                "cash_unit": reused.get("cash_unit"),
                "reused": True,
            })
        for hit in index.get("announcements", []):
            if not is_action_candidate(hit["title"], hit.get("source_kind")):
                continue
            reused = reused_by_url.get(hit["url"])
            if reused:
                fact = {"symbol": symbol, "kind": reused["kind"],
                        "announcement_date": reused.get("announcement_date"),
                        "effective_date": reused["effective_date"],
                        "source_event_date": reused.get("source_event_date", reused["effective_date"]),
                        "cash_per_share": reused.get("cash_per_share"),
                        "new_to_old_ratio": reused.get("new_to_old_ratio"),
                        "source": reused.get("source"),
                        "title": reused.get("title", hit["title"]),
                        "url": hit["url"], "document": reused["document"],
                        "sha256": reused["sha256"],
                        "text_sha256": reused.get("text_sha256"),
                        "joint_order": reused.get("joint_order"),
                        "cash_unit": reused.get("cash_unit"),
                        "reused": True}
                facts.append(fact)
                continue
            candidate = next((item for item in index.get("candidates", [])
                              if item.get("id") == hit.get("id")), None)
            if candidate is None or not candidate.get("text_path"):
                unresolved.append("ACTION_DOCUMENT_OR_TEXT_UNAVAILABLE")
                continue
            text_path = Path(candidate["text_path"])
            if not text_path.exists():
                unresolved.append("ACTION_TEXT_MISSING")
                continue
            text = text_path.read_text(encoding="utf-8")
            # The raw price series is not available here; split effective dates
            # are verified later in the build step.  For event-store completeness
            # we only require official terms at this stage.
            fact, reason = fact_from_candidate_without_prices(symbol, candidate, text, sessions)
            if reason:
                unresolved.append(reason)
            else:
                facts.append(fact)
        if dispositions is not None:
            first_terms = {}
            for fact in facts:
                key = (fact["kind"], fact["effective_date"])
                terms = (fact.get("cash_per_share"), fact.get("new_to_old_ratio"),
                         fact.get("joint_order"), fact.get("cash_unit"))
                prior = first_terms.setdefault(key, (fact["url"], terms))
                status = "CONFIRMED_EVENT" if start < fact["effective_date"] <= end else "OUTSIDE_EFFECTIVE_WINDOW"
                if prior[0] != fact["url"]:
                    status = "DUPLICATE" if prior[1] == terms else "UNRESOLVED"
                dispositions[(symbol, fact["url"])] = status
            for candidate in index["candidates"]:
                dispositions.setdefault((symbol, candidate["url"]), "UNRESOLVED")
        # Deduplicate identical official terms, reject conflicting duplicates.
        deduped = {}
        for fact in facts:
            key = (fact["kind"], fact["effective_date"])
            if key in deduped:
                existing = deduped[key]
                same = (existing.get("cash_per_share") == fact.get("cash_per_share")
                        and existing.get("new_to_old_ratio") == fact.get("new_to_old_ratio"))
                if not same:
                    unresolved.append("CONFLICTING_ACTION_TERMS")
                continue
            deduped[key] = fact
        facts = list(deduped.values())
        if unresolved:
            status = "HISTORY_INCOMPLETE" if not index.get("complete") else "ACTION_UNRESOLVED"
        elif facts:
            status = "CONFIRMED_ACTION"
        elif index.get("complete"):
            status = "CONFIRMED_NO_ACTION"
        else:
            status = "HISTORY_INCOMPLETE"
        for fact in facts:
            fact.update(coverage_start=start, coverage_end=end,
                        history_complete=not unresolved and index.get("complete", False))
            fact["applicable"] = start < fact["effective_date"] <= end
            events.append(fact)
        coverage.append({
            "symbol": symbol,
            "code": row["code"],
            "name": row["master_name"],
            "exchange": row["exchange"],
            "listing_date": row["listing_date"],
            "coverage_start": start,
            "coverage_end": end,
            "source": index.get("source"),
            "history_complete": not unresolved and index.get("complete", False),
            "status": status,
            "event_count": len(facts),
            "applicable_event_count": sum(start < fact["effective_date"] <= end for fact in facts),
            "unresolved": unresolved,
            "reasons": list(index.get("reasons", [])) + unresolved,
            "events": [{"kind": fact["kind"], "effective_date": fact["effective_date"],
                        "cash_per_share": fact.get("cash_per_share"),
                        "new_to_old_ratio": fact.get("new_to_old_ratio")}
                       for fact in facts],
        })
    if verified_indexes is None:
        write_json(out / "actions/events.json", events)
        write_json(out / "actions/coverage.json", coverage)
    return events, coverage


def fact_from_candidate_without_prices(symbol: str, hit: dict, text: str,
                                       sessions: list[str]) -> tuple[dict | None, str | None]:
    """Parse terms during action-store assembly; split effective date is chosen
    with the raw price series later in the build step."""
    title = hit.get("title", "")
    compact_title = re.sub(r"\s+", "", title)
    is_split = bool(re.search(r"份额.{0,2}(?:折算|拆分|分拆|合并)", compact_title))
    is_cash = bool(re.search(r"分红|收益分配|利润分配", compact_title))
    fact = None
    if is_split:
        terms = parse_split_terms(text)
        if terms is None:
            return None, "SPLIT_TERMS_UNPARSED"
        event_date, ratio_text = terms
        later = [day for day in sessions if day > event_date]
        if not later:
            return None, "SPLIT_EFFECTIVE_SESSION_UNVERIFIED"
        fact = {
            "symbol": symbol, "kind": "split",
            "announcement_date": announcement_date(hit),
            "effective_date": later[0],
            "source_event_date": event_date,
            "new_to_old_ratio": ratio_text, "cash_per_share": None,
            "source": "fund_manager_official_disclosure",
            "title": title, "url": hit["url"], "document": hit.get("document"),
            "sha256": hit.get("sha256"), "text_sha256": hit.get("text_sha256"),
            "effective_date_status": "PENDING_PRICE_DISCONTINUITY_CHECK",
        }
    if is_cash:
        terms = parse_cash_terms(text)
        if terms is None:
            return None, "CASH_TERMS_UNPARSED"
        effective, amount = terms
        fact = {
            "symbol": symbol, "kind": "cash",
            "announcement_date": announcement_date(hit),
            "effective_date": effective, "source_event_date": effective,
            "cash_per_share": amount, "new_to_old_ratio": None,
            "source": "fund_manager_official_disclosure",
            "title": title, "url": hit["url"], "document": hit.get("document"),
            "sha256": hit.get("sha256"), "text_sha256": hit.get("text_sha256"),
            "effective_date_status": "OFFICIAL_EX_DATE",
        }
    if fact is None:
        return None, "ACTION_KIND_NOT_RECOGNIZED"
    return fact, None


# ---------------------------------------------------------------------------
# Candidate build and validation
# ---------------------------------------------------------------------------

def load_calendar() -> tuple[list[str], dict, str]:
    manifest_path = V10 / "manifest.json"
    manifest = read_json(manifest_path)
    verify(V10 / "sessions.csv", manifest["calendar"]["csv_sha256"])
    with (V10 / "sessions.csv").open(newline="") as stream:
        import csv
        sessions = [row["trade_date"] for row in csv.DictReader(stream)]
    return sessions, manifest, sha(manifest_path)


def load_references(watch_codes: set[str], target: str) -> dict[str, list[dict]]:
    """Load locally archived Longbridge adjusted series with hash checks."""
    candidates = [V10, PILOT, BACKFILL]
    result = defaultdict(list)
    for base in candidates:
        manifest_path = base / "manifest.json"
        if not manifest_path.exists():
            continue
        try:
            manifest = read_json(manifest_path)
            for spec in manifest.get("instruments", []):
                code = spec["provider_symbol"].split(".")[0]
                if code not in watch_codes:
                    continue
                path = base / spec["prices_csv"]
                if not path.exists():
                    continue
                if spec.get("prices_sha256") and sha(path) != spec["prices_sha256"]:
                    continue
                prices = closes(path, "trade_date")
                prices = {day: value for day, value in prices.items() if day <= target}
                if target not in prices:
                    continue
                result[code].append({
                    "source": "longbridge",
                    "manifest": str(manifest_path),
                    "manifest_sha256": sha(manifest_path),
                    "as_of": manifest.get("as_of"),
                    "path": str(path),
                    "sha256": sha(path),
                    "prices": prices,
                })
        except (ValueError, KeyError, TypeError):
            continue
    # Prefer an archive whose target is the watchlist target.
    for code in list(result):
        result[code].sort(key=lambda row: (row["as_of"] != target, row["as_of"] or ""), reverse=False)
        result[code] = result[code][:2]
    return result


def load_archived_tencent_qfq(watch_codes: set[str], target: str) -> dict[str, dict]:
    """Read explicit qfqday captures from the earlier Tencent audit batches."""
    result = defaultdict(dict)
    for base in (
        ROOT / "data/audits/tencent_etf_validation/v1.0/20261130",
        ROOT / "data/audits/tencent_etf_validation/v1.1/20261130",
    ):
        transport_path = base / "transport.json"
        if not transport_path.exists():
            continue
        transport = read_json(transport_path)
        for key, history in transport.items():
            parts = key.split(".")
            if len(parts) < 3:
                continue
            symbol = ".".join(parts[:2])
            if symbol.split(".")[0] not in watch_codes:
                continue
            attempt = history[-1] if history else None
            if not attempt or attempt.get("status") != "OK":
                continue
            params = (attempt.get("params") or {}).get("param", "").split(",")
            if len(params) < 6:
                continue
            start, end = params[2], params[3]
            try:
                fields = tencent_response_rows(base, key, attempt, start, end)
            except (ValueError, KeyError, TypeError):
                continue
            if "qfqday" not in fields:
                continue
            result[symbol].update(fields["qfqday"])
    return {symbol: {"prices": prices,
                     "source": "archived_tencent_explicit_qfq"}
            for symbol, prices in result.items() if prices}


def read_quoted_closes(path: Path) -> dict[str, Decimal]:
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        column = "quoted_close" if "quoted_close" in (reader.fieldnames or []) else "close"
        return {row["trade_date"]: Decimal(row[column]) for row in reader}


def load_reused_engine(target: str) -> dict[str, dict]:
    result = {}
    for name in ("159327.SZ", "159545.SZ"):
        path = V01 / "adjusted_pilot" / f"{name}.csv"
        if path.exists():
            result[name.split(".")[0]] = {
                "source": "corporate_action_store_v0.1",
                "path": str(path), "sha256": sha(path),
                "prices": read_quoted_closes(path),
            }
    path = V01 / "mixed_calibration/159922.SZ.csv"
    if path.exists():
        result["159922"] = {"source": "corporate_action_store_v0.1_mixed_calibration",
                            "path": str(path), "sha256": sha(path),
                            "prices": read_quoted_closes(path)}
    return result


def action_facts_for(symbol: str, events: list[dict], sessions: list[str],
                     raw: dict[str, Decimal]) -> tuple[list[engine.Action], dict, list[str]]:
    facts = [event for event in events if event["symbol"] == symbol]
    actions = []
    joint = {}
    reasons = []
    for fact in facts:
        if fact.get("effective_date_status") == "PENDING_PRICE_DISCONTINUITY_CHECK":
            chosen = choose_split_effective(
                raw, sessions, fact["source_event_date"],
                Decimal(fact["new_to_old_ratio"]))
            if chosen is None:
                reasons.append("SPLIT_EFFECTIVE_SESSION_UNVERIFIED")
                continue
            fact = {**fact, "effective_date": chosen["effective"],
                    "observed_pre_event_ratio": chosen["observed_ratio"]}
        effective = fact["effective_date"]
        if effective not in sessions:
            reasons.append("EVENT_NOT_IN_TRADING_CALENDAR")
            continue
        if effective not in raw:
            reasons.append("EVENT_EFFECTIVE_CLOSE_MISSING")
            continue
        previous = sessions[sessions.index(effective) - 1]
        amount = fact.get("cash_per_share") or fact.get("new_to_old_ratio")
        if amount is None:
            reasons.append("ACTION_TERMS_MISSING")
            continue
        actions.append(engine.Action(effective, previous, fact["kind"], Decimal(amount)))
        if fact.get("joint_order"):
            joint[effective] = tuple(fact["joint_order"])
    if any(sum(1 for action in actions if action.effective == day) > 1
           for day in {action.effective for action in actions}):
        for day in {action.effective for action in actions}:
            kinds = {action.kind for action in actions if action.effective == day}
            if len(kinds) > 1 and day not in joint:
                reasons.append("SAME_DAY_ACTION_ORDER_UNVERIFIED")
    return actions, joint, reasons


def reference_hpr(out: Path, label: str, symbol: str, prices: dict[str, Decimal],
                  spec: dict, calculate, target: str) -> tuple[dict, dict]:
    path = out / "hpr_reference" / label / f"{symbol}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    write_csv(path, [("trade_date", "close"),
                     *((day, prices[day]) for day in sorted(prices))])
    result = calculate({**spec, "prices_csv": str(path.resolve()),
                        "source": f"{label}_reference",
                        "source_endpoint": label}, target)
    return result, {"path": str(path), "sha256": sha(path)}


def replay_pdf_text(documents):
    if not documents:
        return []
    with tempfile.TemporaryDirectory() as cache:
        completed = subprocess.run(
            ["swift", "-module-cache-path", cache, str(PDF_TEXT), "--batch", *map(str, documents)],
            capture_output=True, text=True, timeout=180, check=True,
        )
    return [(value or "").strip() for value in json.loads(completed.stdout)]


def load_suspension_evidence(out, indexes, price_ledger, start, target):
    directory = out / "actions/suspensions"
    archive_manifest = checked_archive(
        directory, "manifest.json",
        archive_contract(out).get(
            "suspension_manifest_sha256",
            "355e84e5d8c2cf41065387fb4a3edd980a23580a63f431efa5861f241e283224",
        ),
    )
    rows = read_json(archive_manifest)
    records = {}
    paths = []
    for row in rows:
        symbol, url = row["symbol"], row["url"]
        key = (symbol, url)
        notices = {item["url"]: item for item in indexes[symbol]["announcements"]}
        if url not in notices or key in records:
            raise ValueError(f"unbound or duplicate suspension evidence: {key}")
        paths.append(checked_archive(directory, row["file"], row["sha256"]))
        text_path = checked_archive(directory, row["text_file"], row["text_sha256"])
        records[key] = (row, notices[url], text_path.read_text(encoding="utf-8").strip())
    for record, text in zip(records.values(), replay_pdf_text(paths), strict=True):
        if not text or text != record[2]:
            raise ValueError(f"suspension text differs from original: {record[0]['url']}")
    evidence = defaultdict(list)
    for (symbol, url), (row, notice, text) in records.items():
        prior = records.get((symbol, row.get("corroborating_url")))
        if row.get("corroborating_url") and not prior:
            raise ValueError(f"missing prior suspension evidence: {url}")
        fact = suspension_fact(
            text, symbol.split(".")[0],
            corroborating_text=prior[2] if prior else None,
            corroborating_date=prior[1].get("date") if prior else None,
            announcement_date=notice.get("date"),
        )
        if fact is None:
            continue
        day = fact["suspension_date"]
        if not start <= day <= target:
            continue
        supported = []
        for mode in ("raw", "qfq"):
            saved = price_ledger[f"{symbol}.{mode}"][-1]
            capture = checked_archive(out, saved["response"], saved["sha256"])
            fields = decode_tencent(capture.read_text(), tx_symbol(symbol))
            if any(bar[0] == day and Decimal(str(bar[5])) > 0
                   for bars in fields.values() for bar in bars):
                supported.append({"mode": mode, "sha256": saved["sha256"]})
        fact.update({
            "url": url, "announcement_date": notice["date"],
            "document_sha256": row["sha256"], "text_sha256": row["text_sha256"],
            "evidence_document": row["file"],
            "evidence_source_url": url,
            "corroborating_url": row.get("corroborating_url"),
            "corroborating_document": prior[0]["file"] if prior else None,
            "corroborating_document_sha256": prior[0]["sha256"] if prior else None,
            "status": suspension_status(fact, {day} if supported else set()),
            "conflict": supported,
        })
        evidence[symbol].append(fact)
    return dict(evidence)


def matches_joint_notice(text, symbol, events):
    cash = parse_cash_terms(text)
    split = parse_split_terms(text)
    if not cash or not split:
        return False
    compact = re.sub(r"\s+", "", text)
    if "本次分红方案对应的基金份额为在权益登记日实施拆分业务后的基金份额" not in compact:
        return False
    date_match = re.search(r"除权日[:：]?(20\d{2})年(\d{1,2})月(\d{1,2})日", compact)
    if not date_match or date(*map(int, date_match.groups())).isoformat() != cash[0]:
        return False
    joint = {event["kind"]: event for event in events
             if event["symbol"] == symbol and event["effective_date"] == cash[0]
             and event.get("joint_order") == ["split", "cash"]}
    return (set(joint) == {"cash", "split"}
            and joint["cash"]["cash_unit"] == "post_split_share"
            and Decimal(joint["cash"]["cash_per_share"]) == Decimal(cash[1])
            and Decimal(joint["split"]["new_to_old_ratio"]) == Decimal(split[1])
            and split[0] < cash[0])


def verify_action_evidence(out: Path, watchlist: dict, target: str):
    transport = checked_archive(
        out, "actions/transport.json",
        archive_contract(out).get(
            "action_transport_sha256",
            "355c4a1fa43b54a7b97f5c1afdcc073ddde561dcfccd4adb39c9048b39cc759a",
        ),
    )
    archive = DisclosureArchive(out, read_json(transport), workspace=ROOT)
    checked_archive(V01, "events.json",
                    "47681e4cfac7f7e140b6cf4988764163dae2336f7e78057bd16bf7a73a27293c")
    _, reused_by_url = reused_event_index()
    indexes = {}
    text_captures = {}
    for row in watchlist["records"]:
        symbol, code = row["provider_symbol"], row["code"]
        try:
            index = read_json(out / "actions/indexes" / f"{symbol}.json")
            start, query_start = disclosure_window(row, watchlist, target)
            args = (out, None, {}, code)
            if row["exchange"] == "SZSE":
                org, identity, reason = cninfo_identity(*args, 0, fetch=archive.fetch)
                if reason or index["identity"] != {
                    "org_id": org, "response": identity["response"], "sha256": identity["sha256"],
                }:
                    raise ValueError("official disclosure identity mismatch")
                notices, pages, reason = cninfo_index(
                    *args, org, query_start, target, 0, fetch=archive.fetch)
                source = "cninfo_identity_bound_fund_disclosure"
            else:
                notices, pages, reason = sse_index(
                    *args, query_start, target, 0, fetch=archive.fetch)
                source = "sse_fund_disclosure"
            expected = {
                "symbol": symbol, "code": code, "exchange": row["exchange"],
                "coverage_start": start, "index_query_start": query_start,
                "coverage_end": target, "source": source, "complete": True,
                "announcements": notices, "reasons": [],
                "pages": [{"request": page["request"], **{
                    key: page["record"][key] for key in ("response", "sha256", "status")
                }} for page in pages],
            }
            if (reason or any(index.get(key) != value for key, value in expected.items())
                    or any(not query_start <= notice["date"] <= target for notice in notices)):
                raise ValueError("official disclosure index, pagination or window mismatch")
            hits = [notice for notice in notices
                    if is_action_candidate(notice["title"], notice["source_kind"])]
            candidates = index["candidates"]
            if len(hits) != len(candidates):
                raise ValueError("official disclosure candidate count mismatch")
            for hit, candidate in zip(hits, candidates):
                if any(candidate.get(key) != value for key, value in hit.items()):
                    raise ValueError("official disclosure candidate identity mismatch")
                reused = reused_by_url.get(hit["url"])
                archive.check_document(candidate, reused)
                if reused is None:
                    text_captures[Path(candidate["document"])] = Path(candidate["text_path"])
                elif reused["symbol"] != symbol:
                    raise ValueError("reused event is for a different ETF")
            indexes[symbol] = index
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"{symbol}: corporate action evidence failed: {exc}") from exc
    for (document, text_path), text in zip(
        text_captures.items(), replay_pdf_text(text_captures), strict=True
    ):
        if not text or text != text_path.read_text(encoding="utf-8").strip():
            raise ValueError(f"announcement text differs from original: {document.name}")
    dispositions = {}
    events, coverage = build_action_store(
        out, target, verified_indexes=indexes, dispositions=dispositions)
    require_ledger_match(read_json(out / "actions/events.json"),
                         read_json(out / "actions/coverage.json"), events, coverage)
    for (symbol, url), status in tuple(dispositions.items()):
        if status != "UNRESOLVED":
            continue
        candidate = next(hit for hit in indexes[symbol]["candidates"] if hit["url"] == url)
        text = Path(candidate["text_path"]).read_text(encoding="utf-8")
        if matches_joint_notice(text, symbol, events):
            dispositions[(symbol, url)] = "DUPLICATE"
        else:
            raise ValueError(f"{symbol}: unresolved official disclosure candidate: {url}")
    return events, {row["symbol"]: row for row in coverage}, indexes, dispositions


def build(out: Path, candidate: Path, target: str) -> dict:
    manifest = load_watchlist(out)
    sessions, calendar_manifest, calendar_manifest_sha = load_calendar()
    sessions = [day for day in sessions if day <= target]
    if target not in sessions:
        raise ValueError("target is not in the frozen trading calendar")
    price_transport = checked_archive(
        out, "prices/transport.json",
        archive_contract(out).get(
            "price_transport_sha256",
            "2d59967c18bbc46f1fafaa85ef257c97c7a18ff42c4016603576eca7d44bd580",
        ),
    )
    price_ledger = read_json(price_transport)
    events, coverage, indexes, dispositions = verify_action_evidence(out, manifest, target)
    suspension = load_suspension_evidence(
        out, indexes, price_ledger, manifest["window_start"], target)
    watch_codes = {row["code"] for row in manifest["records"]}
    refs = load_references(watch_codes, target)
    reused = load_reused_engine(target)
    archived_qfq = load_archived_tencent_qfq(watch_codes, target)
    candidate.mkdir(parents=True, exist_ok=False)
    write_json(candidate / "evidence_audit.json", {
        "status": "CORPORATE_ACTION_EVIDENCE_VERIFIED", "target": target,
        "transport_sha256": sha(out / "actions/transport.json"),
        "events_sha256": sha(out / "actions/events.json"),
        "coverage_sha256": sha(out / "actions/coverage.json"),
        "indexes": {symbol: sha(out / "actions/indexes" / f"{symbol}.json")
                    for symbol in indexes},
        "dispositions": [{"symbol": symbol, "url": url, "status": status}
                         for (symbol, url), status in sorted(dispositions.items())],
        "suspension_archive_sha256": sha(out / "actions/suspensions/manifest.json"),
        "suspension_notices": suspension,
    })
    (candidate / "prices").mkdir()
    write_csv(candidate / "sessions.csv",
              [("trade_date",), *((day,) for day in sessions)])
    hpr = engine.load_hpr()
    instruments = []
    metric_rows = []
    coverage_rows = []
    diagnostics = []
    tencent_stats = Counter()
    longbridge_stats = Counter()
    reused_stats = Counter()
    archive_stats = Counter()
    for number, row in enumerate(manifest["records"], 1):
        symbol = row["provider_symbol"]
        code = row["code"]
        item = {
            "symbol": code, "provider_symbol": symbol, "exchange": row["exchange"],
            "name": row["master_name"], "watchlist_name": row["watchlist_name"],
            "series_mode": "etf", "currency": "CNY",
            "source": "tencent_raw_day+aksignal_affine_engine",
            "source_endpoint": "newfqkline_get",
            "price_basis": "adjusted_etf_close",
            "price_basis_verified": False,
            "adjustment_method": "qfq",
            "target_date": target, "anchor_date": target,
            "quote_tick": str(TICK), "rounding": "ROUND_HALF_UP",
            "listing_date": row["listing_date"],
            "listing_date_verified": True,
            "listing_evidence": row["listing_evidence"],
            "source_window_start": max(manifest["window_start"], row["listing_date"]),
            "source_window_end": target,
            "point_in_time_verified": False,
            "validation_scope": "close_only",
            "quality_status": "UNAVAILABLE",
            "reasons": [],
        }
        try:
            raw, raw_meta = read_tencent_capture(
                out, price_ledger, symbol, "raw", manifest["window_start"], target)
            qfq, qfq_meta = read_tencent_capture(
                out, price_ledger, symbol, "qfq", manifest["window_start"], target)
        except (ValueError, KeyError) as exc:
            item["reasons"].append(f"RAW_OR_REFERENCE_UNAVAILABLE: {exc}")
            item["raw_capture"] = price_ledger.get(f"{symbol}.raw", [{}])[-1]
            instruments.append(item)
            coverage_rows.append({
                "symbol": symbol, "code": code, "name": row["master_name"],
                "quality_status": "UNAVAILABLE",
                "target_close_available": False, "raw_complete": False,
                "reasons": item["reasons"],
            })
            continue
        item["raw_capture"] = raw_meta
        item["tencent_explicit_qfq"] = qfq_meta
        expected_start = max(manifest["window_start"], row["listing_date"])
        expected = {day for day in sessions if expected_start <= day <= target}
        missing = sorted(expected - raw.keys())
        item.update(first_trade_date=min(raw), last_trade_date=max(raw),
                    trade_days=len(raw), expected_trade_days=len(expected),
                    missing_trade_dates=missing)
        action_row = coverage.get(symbol)
        action_reasons = list(action_row.get("reasons", [])) if action_row else ["ACTION_COVERAGE_MISSING"]
        applicable_events = [
            event for event in events
            if event["symbol"] == symbol
            and expected_start < event["effective_date"] <= target
        ]
        try:
            actions, joint, action_problems = action_facts_for(
                symbol, applicable_events, sessions, raw)
        except (ValueError, KeyError) as exc:
            actions, joint, action_problems = [], {}, [f"ACTION_APPLICATION_FAILED: {exc}"]
        action_reasons.extend(action_problems)
        item["corporate_action_status"] = action_row.get("status") if action_row else "HISTORY_INCOMPLETE"
        item["corporate_action_history_complete"] = bool(
            action_row and action_row.get("history_complete"))
        item["event_count"] = action_row.get("event_count", 0) if action_row else 0
        item["applicable_event_count"] = action_row.get("applicable_event_count", 0) if action_row else 0
        item["events"] = action_row.get("events", []) if action_row else []
        item["applied_actions"] = [
            {"effective_date": action.effective,
             "previous_session": action.previous_session,
             "kind": action.kind, "amount": str(action.amount)}
            for action in actions
        ]
        item["same_day_order"] = {day: list(order) for day, order in joint.items()}
        if action_problems:
            item["reasons"].extend(action_reasons)
            item["quality_status"] = "ACTION_UNRESOLVED"
        try:
            values = engine.adjust_affine(raw, actions, target, same_day_order=joint)
        except (ValueError, KeyError) as exc:
            item["reasons"].append(f"ADJUSTMENT_FAILED: {exc}")
            item["quality_status"] = "UNAVAILABLE"
            instruments.append(item)
            coverage_rows.append({"symbol": symbol, "code": code, "name": row["master_name"],
                                  "quality_status": item["quality_status"],
                                  "target_close_available": target in raw,
                                  "raw_complete": False,
                                  "reasons": item["reasons"]})
            continue
        unrounded = {day: engine.decimal_value(value[0]) for day, value in values.items()}
        quoted = {day: unrounded[day].quantize(TICK, rounding=ROUND_HALF_UP)
                  for day in unrounded}
        price_name = f"{symbol}.adjusted.csv"
        write_csv(candidate / "prices" / price_name, [
            ("trade_date", "close", "adjusted_close_unrounded", "raw_close",
             "scale_exact", "offset_exact", "price_basis", "adjustment_method"),
            *((day, quoted[day], unrounded[day], raw[day], str(values[day][1]),
               str(values[day][2]), "adjusted_etf_close", "qfq")
              for day in sorted(quoted)),
        ])
        item.update(prices_csv=f"prices/{price_name}",
                    prices_sha256=sha(candidate / "prices" / price_name))
        metrics = metric_snapshot(sorted(quoted), [quoted[day] for day in sorted(quoted)], target)
        item["metrics"] = metrics
        hpr_spec = {
            "symbol": code, "provider_symbol": symbol, "series_mode": "etf",
            "price_basis": "adjusted_etf_close", "adjustment_method": "qfq",
            "source": "etf_watchlist_adjusted_price_store_v1.0",
            "source_endpoint": "tencent_raw_day+affine_engine",
            "prices_csv": str((candidate / "prices" / price_name).resolve()),
            "calendar_csv": str((candidate / "sessions.csv").resolve()),
            "calendar_start": sessions[0], "calendar_end": target,
            "listing_date": row["listing_date"], "listing_date_verified": True,
            "source_window_start": expected_start,
            "point_in_time_verified": False,
        }
        hpr_result = hpr(hpr_spec, target)
        item["hpr"] = {key: hpr_result[key] for key in (
            "hpr", "calculation_status", "data_quality_status", "n_observations",
            "expected_observations", "missing_dates", "current_close",
            "window_high", "window_low")}
        item["metrics"]["hpr"] = hpr_result["hpr"]
        item["metrics"]["hpr_status"] = hpr_result["calculation_status"]
        item["metrics"]["hpr_quality"] = hpr_result["data_quality_status"]
        item["metrics"]["hpr_n_observations"] = hpr_result["n_observations"]
        item["metrics"]["hpr_expected_observations"] = hpr_result["expected_observations"]
        item["metrics"]["hpr_missing_dates"] = hpr_result["missing_dates"]
        qfq_compare = engine.compare(unrounded, qfq, target)
        item["tencent_qfq_comparison"] = qfq_compare
        if qfq_compare["overlap"]:
            tencent_stats["overlap"] += qfq_compare["overlap"]
            tencent_stats["matches"] += qfq_compare["exact_after_tick_rounding"]
            tencent_stats["symbols"] += 1
            tencent_stats["full_symbols"] += (
                qfq_compare["exact_after_tick_rounding"] == qfq_compare["overlap"])
            common_qfq = sorted(set(qfq) & set(quoted))
            qfq_hpr, qfq_hpr_source = reference_hpr(
                out, "tencent_qfq", symbol,
                {day: qfq[day] for day in common_qfq}, hpr_spec, hpr, target)
            candidate_qfq_hpr, candidate_qfq_source = reference_hpr(
                out, "candidate_on_tencent_qfq", symbol,
                {day: quoted[day] for day in common_qfq}, hpr_spec, hpr, target)
            qfq_delta = None
            if (candidate_qfq_hpr["hpr"] is not None
                    and qfq_hpr["hpr"] is not None):
                qfq_delta = candidate_qfq_hpr["hpr"] - qfq_hpr["hpr"]
                tencent_stats["hpr_pairs"] += 1
                tencent_stats["hpr_exact"] += qfq_delta == 0
                tencent_stats["hpr_max_abs_delta"] = max(
                    tencent_stats["hpr_max_abs_delta"], abs(qfq_delta))
            item["tencent_qfq_hpr_comparison"] = {
                "candidate_on_common": {key: candidate_qfq_hpr[key] for key in (
                    "hpr", "calculation_status", "data_quality_status")},
                "reference": {key: qfq_hpr[key] for key in (
                    "hpr", "calculation_status", "data_quality_status")},
                "common_sessions": len(common_qfq),
                "delta_vs_reference": qfq_delta,
                "candidate_source": candidate_qfq_source,
                "source": qfq_hpr_source,
            }
        archived = archived_qfq.get(symbol)
        if archived:
            archive_compare = engine.compare(qfq, archived["prices"], target)
            archive_compare["source"] = archived["source"]
            item["reused_tencent_qfq_archive_comparison"] = archive_compare
            if archive_compare["overlap"]:
                archive_stats["symbols"] += 1
                archive_stats["overlap"] += archive_compare["overlap"]
                archive_stats["matches"] += archive_compare["exact_after_tick_rounding"]
                archive_stats["rebased_matches"] += archive_compare[
                    "anchor_rebased_within_half_tick"]
        lb_comparison = {"status": "UNAVAILABLE"}
        for reference in refs.get(code, [])[:1]:
            lb_compare = engine.compare(unrounded, reference["prices"], target)
            lb_compare.update({"as_of": reference["as_of"],
                               "manifest_sha256": reference["manifest_sha256"],
                               "prices_sha256": reference["sha256"]})
            if lb_compare["overlap"]:
                longbridge_stats["overlap"] += lb_compare["overlap"]
                longbridge_stats["matches"] += lb_compare["exact_after_tick_rounding"]
                longbridge_stats["rebased_matches"] += lb_compare["anchor_rebased_within_half_tick"]
                longbridge_stats["symbols"] += 1
                longbridge_stats["full_symbols"] += (
                    lb_compare["exact_after_tick_rounding"] == lb_compare["overlap"])
                common_lb = sorted(set(reference["prices"]) & set(quoted))
                lb_hpr, lb_hpr_source = reference_hpr(
                    out, "longbridge", symbol,
                    {day: reference["prices"][day] for day in common_lb},
                    hpr_spec, hpr, target)
                candidate_lb_hpr, candidate_lb_source = reference_hpr(
                    out, "candidate_on_longbridge", symbol,
                    {day: quoted[day] for day in common_lb}, hpr_spec, hpr, target)
                lb_delta = None
                if (candidate_lb_hpr["hpr"] is not None
                        and lb_hpr["hpr"] is not None):
                    lb_delta = candidate_lb_hpr["hpr"] - lb_hpr["hpr"]
                    longbridge_stats["hpr_pairs"] += 1
                    longbridge_stats["hpr_exact"] += lb_delta == 0
                    longbridge_stats["hpr_max_abs_delta"] = max(
                        longbridge_stats["hpr_max_abs_delta"], abs(lb_delta))
                lb_compare["hpr"] = {
                    "candidate_on_common": {key: candidate_lb_hpr[key] for key in (
                        "hpr", "calculation_status", "data_quality_status")},
                    "reference": {key: lb_hpr[key] for key in (
                        "hpr", "calculation_status", "data_quality_status")},
                    "common_sessions": len(common_lb),
                    "delta_vs_reference": lb_delta,
                    "candidate_source": candidate_lb_source,
                    "source": lb_hpr_source,
                }
            lb_comparison = lb_compare
        item["longbridge_comparison"] = lb_comparison
        reused_compare = {"status": "UNAVAILABLE"}
        if code in reused:
            reused_ref = reused[code]["prices"]
            reused_ref = {day: value for day, value in reused_ref.items() if day <= target}
            reused_compare = engine.compare(unrounded, reused_ref, target)
            reused_compare.update({"path": reused[code]["path"],
                                   "sha256": reused[code]["sha256"]})
            if reused_compare["overlap"]:
                reused_stats["overlap"] += reused_compare["overlap"]
                reused_stats["matches"] += reused_compare["exact_after_tick_rounding"]
                reused_stats["symbols"] += 1
        item["reused_engine_comparison"] = reused_compare
        metric_compare = compare_metric_to_input(metrics, row["original_metrics"])
        item["input_metric_comparison"] = metric_compare
        raw_complete = not missing and target in raw
        action_complete = bool(action_row and action_row.get("history_complete"))
        ma200 = metrics.get("ma200")
        suspension_hits = [hit for hit in suspension.get(symbol, [])
                           if hit["suspension_date"] in set(missing) and not hit.get("conflict")]
        covered_missing = {hit["suspension_date"] for hit in suspension_hits}
        raw_gap_status = None
        if missing:
            raw_gap_status = (
                "OFFICIAL_FULL_DAY_SUSPENSION"
                if covered_missing == set(missing) else "UNEXPLAINED_PROVIDER_GAP"
            )
        conflicts = [hit for hit in suspension.get(symbol, []) if hit.get("conflict")]
        if conflicts:
            status = "SUSPENSION_EVIDENCE_CONFLICT"
            item["reasons"].append("OFFICIAL_SUSPENSION_VOLUME_CONFLICT")
        elif not action_complete:
            status = "ACTION_EVIDENCE_INCOMPLETE"
        elif action_problems:
            status = "ACTION_UNRESOLVED"
        elif target not in raw:
            status = "TARGET_PRICE_MISSING"
        elif missing and raw_gap_status == "OFFICIAL_FULL_DAY_SUSPENSION":
            status = "ACCEPTED_OFFICIAL_SUSPENSION"
        elif missing:
            status = "RAW_PRICE_GAP"
        elif ma200 is None:
            status = "LISTING_LIMITED"
        else:
            status = "ACCEPTED"
        hpr_computable = (
            hpr_result["calculation_status"] in {"OK", "AT_HIGH", "AT_LOW"}
            and status not in {"ACTION_EVIDENCE_INCOMPLETE", "ACTION_UNRESOLVED",
                               "UNAVAILABLE", "TARGET_PRICE_MISSING"}
        )
        item["quality_status"] = status
        item["reasons"].extend(action_reasons if not action_complete else [])
        if missing and raw_gap_status != "OFFICIAL_FULL_DAY_SUSPENSION":
            item["reasons"].append("UNEXPLAINED_MISSING_SESSIONS: " + ",".join(missing))
        if status == "ACCEPTED_OFFICIAL_SUSPENSION":
            item["reasons"].append(
                "OFFICIAL_FULL_DAY_SUSPENSION: " + ",".join(sorted(covered_missing)))
        if status == "LISTING_LIMITED":
            item["reasons"].append(
                f"MA200_UNAVAILABLE_LISTING_HISTORY: {metrics['observations']} sessions")
        item["raw_complete"] = raw_complete
        item["raw_gap_status"] = raw_gap_status
        item["suspension_evidence"] = suspension_hits + conflicts
        item["hpr_computable"] = hpr_computable
        item["hpr_full_quality"] = hpr_result["data_quality_status"] == "FULL"
        item["ma200_computable"] = ma200 is not None
        instruments.append(item)
        metric_rows.append({
            "symbol": symbol, "code": code, "name": row["master_name"],
            "target_date": target, "current_close": metrics["current_close"],
            "ma30": metrics["ma30"], "ma50": metrics["ma50"],
            "ma200": metrics["ma200"], "ma250": metrics["ma250"],
            "deviation_ma30": metrics["deviation_ma30"],
            "deviation_ma50": metrics["deviation_ma50"],
            "deviation_ma200": metrics["deviation_ma200"],
            "deviation_ma250": metrics["deviation_ma250"],
            "hpr": hpr_result["hpr"],
            "hpr_status": hpr_result["calculation_status"],
            "hpr_quality": hpr_result["data_quality_status"],
            "hpr_n_observations": hpr_result["n_observations"],
            "hpr_expected_observations": hpr_result["expected_observations"],
            "observations": metrics["observations"],
            "first_trade_date": metrics["first_trade_date"],
            "missing_trade_dates": len(missing),
            "quality_status": status,
        })
        coverage_rows.append({
            "symbol": symbol, "code": code, "name": row["master_name"],
            "exchange": row["exchange"], "quality_status": status,
            "corporate_action_status": item["corporate_action_status"],
            "target_close_available": target in raw,
            "raw_complete": raw_complete,
            "raw_gap_status": raw_gap_status,
            "suspension_dates": [hit["suspension_date"] for hit in suspension_hits],
            "hpr_computable": hpr_computable,
            "hpr_full_quality": item["hpr_full_quality"],
            "ma200_computable": ma200 is not None,
            "reasons": item["reasons"],
        })
        if row["original_status"] == WATCHLIST_STATUS:
            diagnosis = classify_original_gap(
                listing_date=row["listing_date"],
                first_trade_date=metrics["first_trade_date"],
                target=target,
                observed_sessions=metrics["observations"],
                expected_sessions=len(expected),
                missing_sessions=missing,
                target_available=target in raw,
            )
            diagnosis.update({
                "symbol": symbol, "code": code, "name": row["master_name"],
                "original_status": row["original_status"],
                "listing_date": row["listing_date"],
                "listing_evidence": row["listing_evidence"],
                "first_trade_date": metrics["first_trade_date"],
                "observed_sessions": metrics["observations"],
                "expected_sessions": len(expected),
                "sessions_short_of_200": max(0, 200 - metrics["observations"]),
                "missing_sessions": missing,
                "target_close": str(raw.get(target)) if target in raw else None,
                "longbridge_reference": bool(refs.get(code)),
                "ma50": metrics.get("ma50"),
                "ma200": metrics.get("ma200"),
            })
            diagnostics.append(diagnosis)
        if number % 20 == 0 or number == len(manifest["records"]):
            print(f"build {number}/{len(manifest['records'])}", flush=True)

    write_csv(candidate / "metrics.csv", [
        ("symbol", "code", "name", "target_date", "current_close", "ma30", "ma50",
         "ma200", "ma250", "deviation_ma30", "deviation_ma50", "deviation_ma200",
         "deviation_ma250", "hpr", "hpr_status", "hpr_quality", "hpr_n_observations",
         "hpr_expected_observations", "observations", "first_trade_date",
         "missing_trade_dates", "quality_status"),
        *[tuple(row[key] for key in (
            "symbol", "code", "name", "target_date", "current_close", "ma30", "ma50",
            "ma200", "ma250", "deviation_ma30", "deviation_ma50", "deviation_ma200",
            "deviation_ma250", "hpr", "hpr_status", "hpr_quality", "hpr_n_observations",
            "hpr_expected_observations", "observations", "first_trade_date",
            "missing_trade_dates", "quality_status")) for row in metric_rows],
    ])
    write_csv(out / "coverage.csv", [
        ("symbol", "code", "name", "exchange", "quality_status",
         "corporate_action_status", "target_close_available", "raw_complete",
         "raw_gap_status", "hpr_computable", "hpr_full_quality",
         "ma200_computable", "reasons"),
        *[(row.get("symbol"), row.get("code"), row.get("name"), row.get("exchange"),
           row.get("quality_status"), row.get("corporate_action_status"),
           row.get("target_close_available"), row.get("raw_complete"),
           row.get("raw_gap_status"), row.get("hpr_computable"),
           row.get("hpr_full_quality"), row.get("ma200_computable"),
           " | ".join(row.get("reasons", [])))
          for row in coverage_rows],
    ])
    write_json(out / "diagnostics.json", diagnostics)
    summary = summarize(manifest, instruments, coverage_rows, diagnostics,
                        tencent_stats, longbridge_stats, reused_stats, archive_stats)
    manifest_out = {
        "pipeline_version": "1.1",
        "collection_version": "p3.3a-watchlist-1.1",
        "dataset": "etf_watchlist_adjusted_price",
        "as_of": target,
        "completed_through": target,
        "lookback_years": 2,
        "watchlist_manifest_sha256": sha(out / "watchlist_manifest.json"),
        "evidence_audit": {
            "file": "evidence_audit.json",
            "sha256": sha(candidate / "evidence_audit.json"),
        },
        "corporate_action_store": {
            "version": "0.1",
            "events_sha256": sha(out / "actions/events.json"),
            "coverage_sha256": sha(out / "actions/coverage.json"),
        },
        "adjustment_engine": {
            "version": "0.1",
            "method": "affine_cash_offset_and_split_factor",
            "anchor_date": target,
            "quote_tick": str(TICK),
            "rounding": "ROUND_HALF_UP",
            "same_day_rule": "issuer-evidenced order only",
        },
        "calendar": {
            "csv": "sessions.csv",
            "csv_sha256": sha(candidate / "sessions.csv"),
            "source_manifest_sha256": calendar_manifest_sha,
            "start": sessions[0],
            "end": target,
        },
        "implementation": {
            "watchlist_script_sha256": sha(Path(__file__)),
            "watchlist_module_sha256": sha(ROOT / "src/market_facts/etf_watchlist.py"),
            "evidence_verifier_sha256": sha(ROOT / "scripts/validation/etf_watchlist_evidence.py"),
            "adjustment_engine_sha256": sha(ROOT / "scripts/validation/etf_adjustment_engine.py"),
            "hpr_engine_sha256": sha(ROOT / "src/common/indicators/hpr.py"),
        },
        "instruments": instruments,
        "quality": summary,
    }
    write_json(candidate / "manifest.json", manifest_out)
    summary["candidate_manifest"] = {
        "path": str(candidate / "manifest.json"),
        "sha256": sha(candidate / "manifest.json"),
    }
    summary["candidate_metrics"] = {
        "path": str(candidate / "metrics.csv"),
        "sha256": sha(candidate / "metrics.csv"),
    }
    summary["diagnostics"] = {
        "path": str(out / "diagnostics.json"),
        "sha256": sha(out / "diagnostics.json"),
        "count": len(diagnostics),
    }
    summary["coverage"] = {
        "path": str(out / "coverage.csv"),
        "sha256": sha(out / "coverage.csv"),
    }
    price_ledger = read_json(out / "prices/transport.json")
    action_ledger = read_json(out / "actions/transport.json")
    summary["request_evidence"] = {
        "price_requests": len(price_ledger),
        "price_requests_ok": sum(
            1 for rows in price_ledger.values() if rows and price_attempt_ok(rows[-1])),
        "price_raw_bytes": sum(
            row.get("bytes", 0) for rows in price_ledger.values() for row in rows),
        "action_requests": len(action_ledger),
        "action_requests_ok": sum(
            1 for rows in action_ledger.values()
            if rows and rows[-1].get("status") == "OK"),
        "action_raw_bytes": sum(
            row.get("bytes", 0) for rows in action_ledger.values() for row in rows),
    }
    summary["inputs"] = {
        "watchlist_manifest_sha256": sha(out / "watchlist_manifest.json"),
        "metrics_sha256": manifest["metrics_sha256"],
        "price_transport_sha256": sha(out / "prices/transport.json"),
        "action_transport_sha256": sha(out / "actions/transport.json"),
    }
    summary["limitations"] = [
        "Prices are close-only and not an executable trading quote.",
        "Tencent raw day bars are provider data; no exchange tick validation.",
        "Longbridge ForwardAdjust archives are reused only where locally available.",
        "Corporate actions are bounded to the issuer disclosure index and 90-day pre-window buffer.",
        "Official full-day suspensions remain missing sessions and are not filled.",
        "Provider merge-factor rounding can leave isolated 0.0005 quote differences; HPR is unchanged.",
    ]
    write_json(out / "receipt.json", summary)
    print(json.dumps(summary["acceptance"], ensure_ascii=False, indent=1))
    return summary


def summarize(manifest, instruments, coverage, diagnostics,
              tencent_stats, longbridge_stats, reused_stats, archive_stats) -> dict:
    total = len(manifest["records"])
    action_status = Counter(row.get("corporate_action_status") for row in coverage)
    quality_status = Counter(row.get("quality_status") for row in coverage)
    target_available = sum(1 for row in coverage if row.get("target_close_available"))
    raw_available = sum(1 for row in coverage if row.get("raw_complete"))
    hpr_count = sum(1 for row in coverage if row.get("hpr_computable"))
    ma200_count = sum(1 for row in coverage if row.get("ma200_computable"))
    ma30_count = sum(1 for row in instruments
                     if row.get("metrics", {}).get("ma30") is not None)
    ma50_count = sum(1 for row in instruments
                     if row.get("metrics", {}).get("ma50") is not None)
    ma250_count = sum(1 for row in instruments
                      if row.get("metrics", {}).get("ma250") is not None)
    action_complete = sum(1 for row in coverage
                          if row.get("corporate_action_status") in {"CONFIRMED_ACTION", "CONFIRMED_NO_ACTION"})
    adjusted_trustworthy = sum(1 for row in coverage
                               if row.get("quality_status") in {
                                   "ACCEPTED", "LISTING_LIMITED",
                                   "ACCEPTED_OFFICIAL_SUSPENSION"})
    hpr_full_quality = sum(1 for row in coverage if row.get("hpr_full_quality"))
    official_suspension_gaps = sum(
        1 for row in coverage if row.get("raw_gap_status") == "OFFICIAL_FULL_DAY_SUSPENSION")
    unexplained_gaps = sum(
        1 for row in coverage if row.get("raw_gap_status") == "UNEXPLAINED_PROVIDER_GAP")
    input_ma200_matches = sum(
        1 for row in instruments
        if row.get("input_metric_comparison", {}).get("ma200", {}).get("status") == "MATCH")
    input_ma200_action_matches = sum(
        1 for row in instruments
        if row.get("corporate_action_status") == "CONFIRMED_ACTION"
        and row.get("input_metric_comparison", {}).get("ma200", {}).get("status") == "MATCH")
    input_ma200_action_differs = sum(
        1 for row in instruments
        if row.get("corporate_action_status") == "CONFIRMED_ACTION"
        and row.get("input_metric_comparison", {}).get("ma200", {}).get("status") == "DIFFERS")
    input_ma200_no_action_matches = sum(
        1 for row in instruments
        if row.get("corporate_action_status") == "CONFIRMED_NO_ACTION"
        and row.get("input_metric_comparison", {}).get("ma200", {}).get("status") == "MATCH")
    input_current_matches = sum(
        1 for row in instruments
        if row.get("input_metric_comparison", {}).get("current_close", {}).get("status") == "MATCH")
    tencent_match_rate = (tencent_stats["matches"] / tencent_stats["overlap"]
                          if tencent_stats["overlap"] else None)
    longbridge_match_rate = (longbridge_stats["matches"] / longbridge_stats["overlap"]
                             if longbridge_stats["overlap"] else None)
    acceptance = {
        "watchlist_rows": total,
        "audited_rows": len(instruments),
        "identity_verified": manifest["counts"]["unique_codes"],
        "corporate_action_evidence_complete": action_complete,
        "corporate_action_evidence_rate": action_complete / total,
        "raw_target_available": target_available,
        "raw_target_available_rate": target_available / total,
        "raw_complete_sessions": raw_available,
        "raw_complete_sessions_rate": raw_available / total,
        "adjusted_trustworthy": adjusted_trustworthy,
        "adjusted_trustworthy_rate": adjusted_trustworthy / total,
        "tencent_qfq_symbols": tencent_stats["symbols"],
        "tencent_qfq_overlap": tencent_stats["overlap"],
        "tencent_qfq_matches": tencent_stats["matches"],
        "tencent_qfq_match_rate": tencent_match_rate,
        "tencent_qfq_full_symbols": tencent_stats["full_symbols"],
        "longbridge_symbols": longbridge_stats["symbols"],
        "longbridge_overlap": longbridge_stats["overlap"],
        "longbridge_matches": longbridge_stats["matches"],
        "longbridge_match_rate": longbridge_match_rate,
        "longbridge_full_symbols": longbridge_stats["full_symbols"],
        "longbridge_rebased_matches": longbridge_stats["rebased_matches"],
        "tencent_qfq_hpr_pairs": tencent_stats["hpr_pairs"],
        "tencent_qfq_hpr_exact": tencent_stats["hpr_exact"],
        "tencent_qfq_hpr_max_abs_delta": tencent_stats["hpr_max_abs_delta"],
        "longbridge_hpr_pairs": longbridge_stats["hpr_pairs"],
        "longbridge_hpr_exact": longbridge_stats["hpr_exact"],
        "longbridge_hpr_max_abs_delta": longbridge_stats["hpr_max_abs_delta"],
        "reused_engine_symbols": reused_stats["symbols"],
        "reused_engine_overlap": reused_stats["overlap"],
        "reused_engine_matches": reused_stats["matches"],
        "reused_tencent_qfq_archive_symbols": archive_stats["symbols"],
        "reused_tencent_qfq_archive_overlap": archive_stats["overlap"],
        "reused_tencent_qfq_archive_matches": archive_stats["matches"],
        "reused_tencent_qfq_archive_rebased_matches": archive_stats["rebased_matches"],
        "official_suspension_gap_symbols": official_suspension_gaps,
        "unexplained_price_gap_symbols": unexplained_gaps,
        "hpr_computable": hpr_count,
        "hpr_computable_rate": hpr_count / total,
        "hpr_full_quality": hpr_full_quality,
        "hpr_full_quality_rate": hpr_full_quality / total,
        "ma30_computable": ma30_count,
        "ma30_computable_rate": ma30_count / total,
        "ma50_computable": ma50_count,
        "ma50_computable_rate": ma50_count / total,
        "ma200_computable": ma200_count,
        "ma200_computable_rate": ma200_count / total,
        "ma250_computable": ma250_count,
        "ma250_computable_rate": ma250_count / total,
        "original_missing_window": len(diagnostics),
        "original_missing_window_classified": len(diagnostics),
        "input_current_close_matches": input_current_matches,
        "input_ma200_matches": input_ma200_matches,
        "input_ma200_matches_no_action": input_ma200_no_action_matches,
        "input_ma200_matches_with_action": input_ma200_action_matches,
        "input_ma200_differs_with_action": input_ma200_action_differs,
    }
    problems = []
    for row in coverage:
        if row.get("quality_status") not in {
                "ACCEPTED", "LISTING_LIMITED", "ACCEPTED_OFFICIAL_SUSPENSION"}:
            problems.append({"symbol": row["symbol"], "status": row.get("quality_status"),
                             "reasons": row.get("reasons", [])})
    status = "PARTIAL"
    if (acceptance["audited_rows"] == total
            and acceptance["corporate_action_evidence_rate"] == 1
            and acceptance["raw_target_available_rate"] == 1
            and acceptance["adjusted_trustworthy_rate"] == 1
            and acceptance["hpr_computable_rate"] == 1):
        status = "WATCHLIST_ACCEPTED_WITH_DECLARED_LIMITATIONS"
    return {
        "version": "1.0",
        "status": status,
        "as_of": manifest["as_of"],
        "window_start": manifest["window_start"],
        "acceptance": acceptance,
        "action_status_counts": dict(action_status),
        "quality_status_counts": dict(quality_status),
        "diagnostics": diagnostics,
        "unresolved": problems,
        "not_computable_ma200": [
            {"symbol": row["symbol"], "name": row["name"],
             "status": row.get("quality_status"),
             "reasons": row.get("reasons", [])}
            for row in coverage if not row.get("ma200_computable")
        ],
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def cmd_prepare(args):
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    if (out / "watchlist_manifest.json").exists():
        raise ValueError("watchlist manifest already exists; use a new output directory")
    inputs = out / "inputs"
    inputs.mkdir(exist_ok=True)
    metrics_copy = inputs / "metrics.csv"
    metrics_copy.write_bytes(Path(args.metrics).read_bytes())
    frozen = freeze_watchlist(metrics_copy, ROSTER, ROSTER_MANIFEST,
                              SSE_LISTING, args.target)
    frozen["counts"]["input_rows"] = len(frozen["records"])
    write_json(out / "watchlist_manifest.json", frozen)
    write_csv(out / "watchlist.csv", [
        ("rank", "code", "provider_symbol", "watchlist_name", "master_name",
         "exchange", "listing_date", "listing_evidence", "identity_status",
         "original_status"),
        *[(row["rank"], row["code"], row["provider_symbol"], row["watchlist_name"],
           row["master_name"], row["exchange"], row["listing_date"],
           row["listing_evidence"], row["identity_status"], row["original_status"])
          for row in frozen["records"]],
    ])
    print(json.dumps(frozen["counts"], ensure_ascii=False, indent=1))


def cmd_collect_prices(args):
    collect_prices(args.out, args.target, args.interval, args.limit)


def cmd_collect_actions(args):
    collect_actions(args.out, args.target, args.interval, args.limit)


def cmd_build(args):
    build(args.out, args.candidate, args.target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--candidate", type=Path, default=CANDIDATE)
    parser.add_argument("--target", default="2026-11-27")
    parser.add_argument("--interval", type=float, default=0.7)
    sub = parser.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("prepare")
    prepare.add_argument("--metrics", type=Path, required=True)
    prepare.set_defaults(func=cmd_prepare)
    prices = sub.add_parser("collect-prices")
    prices.add_argument("--limit", type=int)
    prices.set_defaults(func=cmd_collect_prices)
    actions = sub.add_parser("collect-actions")
    actions.add_argument("--limit", type=int)
    actions.set_defaults(func=cmd_collect_actions)
    actions_build = sub.add_parser("build-actions")
    actions_build.set_defaults(func=lambda args: build_action_store(args.out, args.target))
    build_cmd = sub.add_parser("build")
    build_cmd.set_defaults(func=cmd_build)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = args.func(args)
        if isinstance(result, tuple):
            print(json.dumps({"events": len(result[0]), "coverage": len(result[1])},
                             ensure_ascii=False))


if __name__ == "__main__":
    main()
