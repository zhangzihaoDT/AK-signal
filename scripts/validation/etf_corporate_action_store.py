"""ETF Corporate Action Store V0.1. Research capture and evidence-only replay."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import fcntl
import hashlib
from pathlib import Path
import re
import time
from urllib.parse import urljoin

import requests

from src.market_facts.etf_adjusted import Action, TICK, adjust_affine, compare, decimal_value
from scripts.validation import etf_adjustment_engine as legacy
from scripts.validation.validate_tencent_adjustment import OUT as SEMANTICS, V1
from scripts.validation.validate_tencent_etf import BACKFILL, PILOT, closes, digest, read_json, verify, write_json
from src.market_facts.etf_adjusted_build import write_csv
from src.market_facts.etf_adjusted_plan import canonical

OUT = Path("data/audits/etf_corporate_actions/v0.1/20261130")
CNINFO = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
IDENTITY = "https://www.cninfo.com.cn/new/information/topSearch/query"
STATIC = "https://static.cninfo.com.cn/"
SSE = "https://query.sse.com.cn/commonQuery.do"
SSE_REFERER = "https://www.sse.com.cn/disclosure/fund/announcement/index.shtml"
EM = "https://fundf10.eastmoney.com/fhsp_{}.html"
HEADERS = {"User-Agent": "Mozilla/5.0", "Origin": "https://www.cninfo.com.cn",
           "Referer": "https://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure/list/search",
           "X-Requested-With": "XMLHttpRequest"}
WINDOW = "2024-11-27~2026-11-30"
TERMS = ("分红公告", "收益分配公告", "份额拆分", "份额折算", "份额合并")
PAGE_SIZE = 30
ACTION_TITLE = re.compile(r"分红|收益分配|份额.{0,2}(?:折算|拆分|分拆|合并)")


def frozen_inputs():
    roster_path = BACKFILL / "plan.json"
    roster = read_json(roster_path)
    archive = read_json(BACKFILL / "manifest.json")
    if hashlib.sha256(canonical(roster)).hexdigest() != archive["plan_sha256"]:
        raise ValueError("roster hash differs from the backfill manifest")
    names = {row["provider_symbol"]: row for row in roster["records"]}
    semantics = SEMANTICS / "receipt.json"
    semantics_receipt = read_json(semantics)
    verify(SEMANTICS / "transport.json", semantics_receipt["transport_sha256"])
    verify(V1 / "receipt.json", semantics_receipt["v1_receipt_sha256"])
    v1 = read_json(V1 / "receipt.json")
    verify(V1 / "plan.json", v1["plan_sha256"])
    plan = {row["provider_symbol"]: row for row in read_json(V1 / "plan.json")["items"]}
    pilot = sorted({row["symbol"] for row in semantics_receipt["segments"]})
    if len(names) != len(roster["records"]) or len(names) != 1719 or len(pilot) != 93 or not set(pilot) <= names.keys():
        raise ValueError("unexpected master or day cohort")
    return names, {symbol: plan[symbol] for symbol in pilot}, {
        str(path): digest(path) for path in (roster_path, semantics, V1 / "plan.json")}


def get_response(out, session, ledger, key, method, url, *, data=None, headers=None):
    if key in ledger:
        saved = ledger[key]
        if (saved["url"], saved["data"]) != (url, data):
            raise ValueError(f"request changed: {key}")
        if "file" in saved:
            verify(out / saved["file"], saved["sha256"])
        return saved
    start = time.monotonic()
    record = {"url": url, "data": data, "http_status": None,
              "collected_at": datetime.now(timezone.utc).isoformat()}
    try:
        arguments = {"params" if method == "GET" else "data": data}
        response = session.request(method, url, headers=headers, timeout=(5, 12), **arguments)
        record["http_status"] = response.status_code
        path = out / "raw" / f"{key}.bin"
        path.write_bytes(response.content)
        record.update(file=str(path.relative_to(out)), sha256=digest(path), bytes=len(response.content))
    except requests.RequestException as exc:
        record["error"] = type(exc).__name__
    record["elapsed_seconds"] = round(time.monotonic() - start, 3)
    ledger[key] = record
    write_json(out / "transport.json", ledger)
    time.sleep(1)
    return record


def payload(page, term=None, stock=None):
    return {"pageNum": page, "pageSize": PAGE_SIZE, "column": "fund", "tabName": "fulltext",
            "seDate": WINDOW, "isHLtitle": "false", **({"searchkey": term} if term else {"stock": stock})}


def page_query(out, session, ledger, key, data):
    row = get_response(out, session, ledger, key, "POST", CNINFO, data=data, headers=HEADERS)
    if row["http_status"] != 200:
        return None
    try:
        body = read_json(out / row["file"])
        if not isinstance(body["totalAnnouncement"], int) or not isinstance(body["hasMore"], bool):
            return None
        return body
    except (ValueError, KeyError, TypeError):
        return None


def collect(out, mode):
    names, pilot, signatures = frozen_inputs()
    out.mkdir(parents=True, exist_ok=True)
    (out / "raw").mkdir(exist_ok=True)
    plan_path = out / "inputs.json"
    plan = {"inputs": signatures, "pilot": list(pilot), "announcement_window": WINDOW}
    if plan_path.exists() and read_json(plan_path) != plan:
        raise ValueError("source plan changed")
    write_json(plan_path, plan)
    ledger_path = out / "transport.json"
    ledger = read_json(ledger_path) if ledger_path.exists() else {}
    with requests.Session() as session:
        if mode == "discovery":
            for symbol in pilot:
                code = symbol.split(".")[0]
                row = get_response(out, session, ledger, f"em.{symbol}", "GET", EM.format(code))
                if row["http_status"] in (403, 429):
                    break
            return
        if mode == "sse":
            headers = {"Referer": SSE_REFERER, "User-Agent": HEADERS["User-Agent"]}
            if any(value["http_status"] in (403, 429) for value in ledger.values()):
                return
            for symbol, scope in pilot.items():
                if not symbol.endswith(".SH"):
                    continue
                code = symbol.split(".")[0]
                for page in range(1, 21):
                    data = {"isPagination": "true", "pageHelp.pageSize": 25,
                            "pageHelp.pageNo": page, "pageHelp.beginPage": page,
                            "pageHelp.cacheSize": 1, "pageHelp.endPage": page,
                            "type": "inParams", "sqlId": "COMMON_PL_JJXX_JJGG_NEW_L",
                            "TITLE": "", "BULLETIN_TYPE": "", "SECURITY_CODE": code,
                            "START_DATE": min(scope["start"], WINDOW.split("~")[0]),
                            "END_DATE": scope["end"], "DATE_DESC": "1"}
                    key = f"sse.index.{code}.{page}"
                    item = get_response(out, session, ledger, key, "GET", SSE, data=data, headers=headers)
                    if item["http_status"] in (403, 429):
                        return
                    if item["http_status"] != 200:
                        break
                    body = read_json(out / item["file"])
                    for hit in body.get("result") or []:
                        relative = hit["URL"]
                        if (hit["SECURITY_CODE"] != code or not ACTION_TITLE.search(hit["TITLE"])
                                or not re.fullmatch(r"/disclosure/fund/announcement/c/new/\d{4}-\d{2}-\d{2}/[A-Za-z0-9_.]+\.pdf", relative, re.I)):
                            continue
                        doc_key = "sse.doc." + Path(relative).stem
                        doc = get_response(out, session, ledger, doc_key, "GET",
                                           urljoin(SSE_REFERER, relative), headers=headers)
                        if doc["http_status"] in (403, 429):
                            return
                    if page >= int(body["pageHelp"]["pageCount"]):
                        break
                print(symbol, flush=True)
            return
        if any(row["http_status"] in (403, 429) for key, row in ledger.items() if key.startswith("cn.")):
            print("Official source access limit was recorded; capture stopped.", flush=True)
            return
        if mode == "official":
            for number, term in enumerate(TERMS):
                for page in range(1, 21):
                    key = f"cn.search.{number}.{page}"
                    result = page_query(out, session, ledger, key, payload(page, term=term))
                    if ledger[key]["http_status"] in (403, 429):
                        return
                    if result is None or not result["hasMore"]:
                        break
            return
        if mode == "indexed":
            legacy = legacy.OUT / "evidence" / "approved_ledger.json"
            reused = read_json(legacy)
            for symbol, scope in pilot.items():
                if symbol in reused:
                    continue
                code, market = symbol.split(".")
                key = f"cn.identity.{code}"
                identity = get_response(out, session, ledger, key, "POST", IDENTITY,
                                        data={"keyWord": code, "maxNum": 10}, headers=HEADERS)
                if identity["http_status"] in (403, 429):
                    return
                if identity["http_status"] != 200:
                    continue
                try:
                    hits = [row for row in read_json(out / identity["file"])
                            if row.get("code") == code and row.get("type") == "fund"
                            and row.get("category") == "ETF" and row.get("orgId")]
                except (ValueError, TypeError, AttributeError):
                    continue
                if len(hits) != 1:
                    continue
                for page in range(1, 21):
                    key = f"cn.index.{code}.{page}"
                    data = payload(page, stock=f"{code},{hits[0]['orgId']}")
                    data["seDate"] = f"{min(scope['start'], WINDOW.split('~')[0])}~{scope['end']}"
                    index = page_query(out, session, ledger, key, data)
                    if ledger[key]["http_status"] in (403, 429):
                        return
                    if index is None:
                        break
                    for row in index.get("announcements") or []:
                        if row["secCode"] != code or not ACTION_TITLE.search(row["announcementTitle"]):
                            continue
                        ident = row["announcementId"]
                        relative = row["adjunctUrl"]
                        if not re.fullmatch(r"finalpage/\d{4}-\d{2}-\d{2}/\d+\.[pP][dD][fF]", relative):
                            continue
                        doc = get_response(out, session, ledger, f"cn.doc.{code}.{ident}", "GET", STATIC + relative)
                        if doc["http_status"] in (403, 429):
                            return
                    if not index["hasMore"]:
                        break
                print(symbol, flush=True)
            return
        raise ValueError(mode)


def transport_at(directory):
    path = directory / "transport.json"
    return read_json(path) if path.exists() else {}


def read_capture(directory, record, *, parse_json=True):
    if record["http_status"] != 200:
        return None
    path = directory / record["file"]
    verify(path, record["sha256"])
    return read_json(path) if parse_json else path.read_bytes()


def official_search(directory, transport, names):
    by_id = {}
    codes = {symbol.split(".")[0]: symbol for symbol in names}
    statement = {}
    for number, term in enumerate(TERMS):
        rows = [(key, record) for key, record in transport.items() if key.startswith(f"cn.search.{number}.")]
        pages = [read_capture(directory, record) for _, record in rows]
        pages = [page for page in pages if page is not None]
        if not pages:
            statement[term] = {"pages": 0, "covered_query": False}
            continue
        hits = [row for page in pages for row in page.get("announcements") or []]
        total = pages[0]["totalAnnouncement"]
        covered = (not pages[-1]["hasMore"] and len({x["announcementId"] for x in hits}) == total
                   and len(hits) == total and all(p["totalAnnouncement"] == total for p in pages))
        statement[term] = {"pages": len(pages), "rows": len(hits), "reported": total,
                           "covered_query": covered}
        for hit in hits:
            symbol = codes.get(hit["secCode"])
            if symbol is not None and ACTION_TITLE.search(hit["announcementTitle"]):
                by_id[(symbol, hit["announcementId"])] = hit
    return by_id, statement


def discovery_index(directory, transport, pilot):
    from bs4 import BeautifulSoup
    result = {}
    for key, attempt in transport.items():
        raw = read_capture(directory, attempt, parse_json=False)
        if not raw:
            continue
        symbol = key.removeprefix("em.")
        code = symbol.split(".")[0]
        soup = BeautifulSoup(raw, "html.parser")
        if not soup.title or f"({code})" not in soup.title.get_text():
            continue
        if not (soup.select_one("table.cfxq") and soup.select_one("table.fhxq")):
            continue
        dates = []
        for table in soup.select("table.cfxq, table.fhxq"):
            cash = "cfxq" in table.get("class", ())
            for row in table.select("tr"):
                cells = [cell.get_text(" ", strip=True) for cell in row.select("td")]
                column = 2 if cash else 1
                if len(cells) <= column or not re.fullmatch(r"20\d\d-\d\d-\d\d", cells[column]):
                    continue
                day = cells[column]
                if pilot[symbol]["start"] <= day <= pilot[symbol]["end"]:
                    dates.append({"kind": "cash" if cash else "split", "display_date": day,
                                  "raw_fields": cells})
        result[symbol] = {"source": attempt["url"], "sha256": attempt["sha256"],
                          "status": "LEADS_FOUND" if dates else "NO_LEADS", "leads": dates}
    return result


def validate_pages(symbol, scope, pages):
    code = symbol.split(".")[0]
    if not pages or any(body is None for _, body in pages):
        return None
    records = [row for _, body in pages for row in body.get("announcements") or []]
    requested = {row["data"]["seDate"] for row, _ in pages}
    organizations = {row["data"]["stock"] for row, _ in pages}
    first, last = pages[0][0]["data"]["seDate"].split("~")
    if (not records or len(requested) != 1 or len(organizations) != 1
            or not next(iter(organizations)).startswith(f"{code},")
            or not first <= scope["start"] <= scope["end"] <= last
            or any(a["data"]["pageNum"] != number for number, (a, _) in enumerate(pages, 1))
            or any(r["secCode"] != code for r in records)
            or any(body["totalAnnouncement"] != len(records)
                   or body["hasMore"] != (n < len(pages))
                   for n, (_, body) in enumerate(pages, 1))
            or len({row["announcementId"] for row in records}) != len(records)):
        return None
    return records


def validate_sse_pages(symbol, scope, pages):
    code = symbol.split(".")[0]
    if not pages or any(body is None for _, body in pages):
        return None
    records = [row for _, body in pages for row in body.get("result") or []]
    if (not records or any(row["SECURITY_CODE"] != code for row in records)
            or len({(row["SSEDATE"], row["TITLE"], row["URL"]) for row in records}) != len(records)):
        return None
    for number, (attempt, body) in enumerate(pages, 1):
        request = attempt["data"]
        info = body["pageHelp"]
        if (request["SECURITY_CODE"] != code
                or not request["START_DATE"] <= scope["start"] <= scope["end"] <= request["END_DATE"]
                or int(info["pageNo"]) != number or int(info["pageCount"]) != len(pages)
                or int(info["total"]) != len(records)):
            return None
    return [{"announcementId": row["URL"], "announcementTitle": row["TITLE"],
             "adjunctUrl": urljoin(SSE_REFERER, row["URL"]),
             "source_kind": row.get("ORG_BULLETIN_TYPE_DESC")} for row in records]


def notice_date(hit):
    match = re.search(r"/(20\d\d-\d\d-\d\d)/", hit["adjunctUrl"])
    return match[1] if match else None


def cash_terms(text):
    import datetime as dt
    m = re.search(r"除息日\s*[:：]?\s*(20\d{2})\s*[年/-]\s*(\d{1,2})\s*[月/-]\s*(\d{1,2})", text)
    a = re.search(r"本次(?:基金)?分红方案\s*[（(][^）)]*?元\s*/\s*(\d+)\s*份[^）)]*[）)]\s*(\d+(?:\.\d+)?)",
                  text, re.S)
    if not m or not a:
        return None
    amount = Decimal(a[2]) / int(a[1])
    if amount <= 0:
        return None
    return dt.date(*map(int, m.groups())).isoformat(), str(amount)


def event_from_notice(directory, transport, symbol, hit):
    code = symbol.split(".")[0]
    key = f"cn.doc.{code}.{hit['announcementId']}"
    doc = transport.get(key)
    if not doc or doc["http_status"] != 200 or not notice_date(hit):
        return None
    path = directory / doc["file"]
    verify(path, doc["sha256"])
    text_path = path.with_suffix(".bin.txt")
    if not text_path.exists() or not path.read_bytes().startswith(b"%PDF-"):
        return None
    title = hit["announcementTitle"]
    text = text_path.read_text()
    if not title.endswith(("分红公告", "收益分配公告")) or code not in text:
        return None
    terms = cash_terms(text)
    if terms is None:
        return None
    effective, amount = terms
    if notice_date(hit) > effective:
        return None
    return {
        "symbol": symbol, "kind": "cash", "announcement_date": notice_date(hit),
        "effective_date": effective, "cash_per_share": amount, "new_to_old_ratio": None,
        "source": "fund_manager_via_cninfo", "title": title, "url": doc["url"],
        "document": str(path), "sha256": doc["sha256"], "text_sha256": digest(text_path),
    }


def previous_facts():
    path = legacy.OUT / "evidence" / "approved_ledger.json"
    archive = read_json(path)
    evidence = legacy.OUT / "evidence"
    old_receipt = read_json(legacy.OUT / "receipt.json")
    verify(path, old_receipt["official_ledger_sha256"])
    facts = defaultdict(list)
    for symbol, index in archive.items():
        legacy.check_ledger(evidence, symbol, index, index["start"], index["end"])
        for row in index["events"]:
            facts[symbol].append({
                "symbol": symbol, "kind": "cash",
                "announcement_date": notice_date({"adjunctUrl": row["url"]}),
                "effective_date": row["effective"], "cash_per_share": row["amount_per_share"],
                "new_to_old_ratio": None, "source": "fund_manager_via_cninfo",
                "title": row["title"], "url": row["url"],
                "document": str(evidence / row["file"]), "sha256": row["sha256"],
            })
    for item in old_receipt["records"]:
        symbol = item["symbol"]
        proof = item["evidence"]
        if proof.get("kind") != "split":
            continue
        verify(Path(proof["local_notice"]), proof["notice_sha256"])
        facts[symbol].append({
            "symbol": symbol, "kind": "split",
            "announcement_date": notice_date({"adjunctUrl": proof["notice"]}),
            "effective_date": proof["effective"], "registration_or_pre_event": proof["previous_session"],
            "cash_per_share": None, "new_to_old_ratio": proof["amount_per_share_or_new_to_old_ratio"],
            "source": "fund_manager_via_cninfo", "url": proof["notice"],
            "document": proof["local_notice"], "sha256": proof["notice_sha256"],
        })
    return facts, archive


def prelisting_conversion(directory, transport):
    names = ("sse.doc.551000_20250711_9YFS", "sse.doc.551000_20250712_EOAF")
    docs = [transport.get(key) for key in names]
    if any(doc is None or doc["http_status"] != 200 for doc in docs):
        return {}, None
    texts = []
    for doc in docs:
        raw = read_capture(directory, doc, parse_json=False)
        path = (directory / doc["file"]).with_suffix(".bin.txt")
        if not raw.startswith(b"%PDF-") or not path.exists():
            return {}, None
        texts.append(re.sub(r"\s+", "", path.read_text()))
    if (any("基金代码：551000" not in text and "基金代码:551000" not in text for text in texts)
            or any("份额/100" not in text for text in texts)
            or "2025年7月10日进行了变更登记" not in texts[1]):
        return {}, None
    outcome = docs[-1]
    fact = {"symbol": "551000.SH", "kind": "split", "announcement_date": "2025-07-12",
            "effective_date": "2025-07-10", "new_to_old_ratio": "0.01", "cash_per_share": None,
            "source": "fund_manager_via_sse", "source_note": "pre_listing_subscription_conversion",
            "url": outcome["url"], "document": str(directory / outcome["file"]), "sha256": outcome["sha256"],
            "corroboration": [{"url": doc["url"], "sha256": doc["sha256"]} for doc in docs]}
    return {"/" + doc["url"].split("/", 3)[-1] for doc in docs}, fact


def quality(facts, complete):
    return "CONFIRMED_ACTION" if facts else "CONFIRMED_NO_ACTION" if complete else "HISTORY_INCOMPLETE"


def assemble(out):
    names, pilot, signature = frozen_inputs()
    directories = {mode: out / mode for mode in ("indexed", "official", "discovery", "sse")}
    transport = {mode: transport_at(directory) for mode, directory in directories.items()}
    search, search_summary = official_search(directories["official"], transport["official"], names)
    discovery = discovery_index(directories["discovery"], transport["discovery"], pilot)
    known, legacy = previous_facts()
    sse_resolved, sse_conversion = prelisting_conversion(directories["sse"], transport["sse"])
    profiles = {}
    all_facts = []
    official_candidates = Counter(symbol for symbol, _ in search)
    indexed = transport["indexed"]
    for symbol in names:
        scope = pilot.get(symbol)
        facts = list(known.get(symbol, ()))
        code = symbol.split(".")[0]
        profile = {"symbol": symbol, "pilot": scope is not None, "discovery": discovery.get(symbol),
                   **{field: names[symbol][field] for field in ("listing_date", "listing_evidence")},
                   "requested_window": [scope["start"], scope["end"]] if scope else None,
                   "market_search_candidates": official_candidates[symbol], "history_complete": False,
                   "coverage_start": None, "coverage_end": None, "official_documents": [],
                   "unresolved_candidates": [], "reasons": []}
        if scope is None:
            if symbol in legacy:
                profile.update(history_complete=True, coverage_start=legacy[symbol]["start"],
                               coverage_end=legacy[symbol]["end"], source="v0.1_adjustment_poc_disclosures")
            profile["reasons"].append("OUTSIDE_DAY_PILOT")
        elif symbol in legacy:
            old = legacy[symbol]
            if old["start"] > scope["start"] or old["end"] < scope["end"]:
                raise ValueError(f"reused disclosure does not span pilot window: {symbol}")
            profile.update(history_complete=True, coverage_start=scope["start"], coverage_end=scope["end"],
                           source="reused_cninfo_fund_disclosure_index",
                           official_documents=old["archives"], announcement_count=old["count"])
        else:
            market_sh = symbol.endswith(".SH")
            venue = "sse" if market_sh else "indexed"
            prefix = "sse.index" if market_sh else "cn.index"
            pages = [(attempt, read_capture(directories[venue], attempt))
                     for key, attempt in transport[venue].items() if key.startswith(f"{prefix}.{code}.")]
            records = validate_sse_pages(symbol, scope, pages) if market_sh else validate_pages(symbol, scope, pages)
            profile["official_documents"] = [{key: row[key] for key in ("url", "file", "sha256") if key in row}
                                             for row, _ in pages]
            if records is None:
                profile["reasons"].append("OFFICIAL_INDEX_NOT_COMPLETE")
            else:
                profile["announcement_count"] = len(records)
                profile["source"] = "sse_fund_disclosure_index" if market_sh else "cninfo_identity_bound_fund_disclosure_index"
                if symbol == "551000.SH" and sse_conversion:
                    if sse_resolved <= {row["announcementId"] for row in records}:
                        facts.append(sse_conversion)
                for hit in records:
                    if symbol == "551000.SH" and facts and hit["announcementId"] in sse_resolved:
                        continue
                    if (not ACTION_TITLE.search(hit["announcementTitle"])
                            and hit.get("source_kind") not in {"收益分配", "份额折算", "份额拆分"}):
                        continue
                    fact = None if market_sh else event_from_notice(directories["indexed"], indexed, symbol, hit)
                    if fact is None:
                        profile["unresolved_candidates"].append({"id": hit["announcementId"],
                             "title": hit["announcementTitle"], "url": urljoin(STATIC, hit["adjunctUrl"])})
                    elif scope["start"] <= fact["effective_date"] <= scope["end"]:
                        facts.append(fact)
                picked = {(row["kind"], row["effective_date"]) for row in facts}
                leads = {(row["kind"], row["display_date"])
                         for row in discovery.get(symbol, {}).get("leads", [])}
                unmatched = leads - picked
                if unmatched:
                    profile["reasons"].append("UNRECONCILED_DISCOVERY_LEADS")
                ids = {hit["announcementId"] for hit in records}
                title_dates = {(hit["announcementTitle"], notice_date(hit)) for hit in records}
                outside = sorted(ident for (s, ident), hit in search.items() if s == symbol
                                 and ident not in ids
                                 and (hit["announcementTitle"], notice_date(hit)) not in title_dates)
                if outside:
                    profile["reasons"].append("MARKET_SEARCH_AND_INDEX_DIFFER")
                if profile["unresolved_candidates"] or len(picked) != len(facts):
                    profile["reasons"].append("UNRESOLVED_OR_DUPLICATE_ACTION")
                if symbol not in discovery:
                    profile["reasons"].append("SECONDARY_DISCOVERY_NOT_AVAILABLE")
                if not profile["reasons"]:
                    profile.update(history_complete=True, coverage_start=scope["start"], coverage_end=scope["end"])
        profile["event_count"] = len(facts)
        profile["applicable_event_count"] = (
            sum(scope["start"] < fact["effective_date"] <= scope["end"] for fact in facts)
            if scope else None)
        profile["status"] = quality(facts, profile["history_complete"])
        profiles[symbol] = profile
        all_facts.extend(facts)
    return profiles, all_facts, pilot, signature, transport, search_summary, len(search)


def rows_for_close(values):
    return {day: decimal_value(row[0]) for day, row in values.items()}


def case_report(out, symbol, scope, raw, actions, spec, references, calculate, *, joint=None):
    target = scope["end"]
    values = adjust_affine(raw, actions, target, same_day_order=joint)
    evaluated = rows_for_close(values)
    path = out / f"{symbol}.csv"
    write_csv(path, [("trade_date", "raw_close", "close", "scale_exact", "offset_exact", "quoted_close"),
                     *((day, raw[day], evaluated[day], str(values[day][1]), str(values[day][2]),
                        evaluated[day].quantize(TICK, rounding=ROUND_HALF_UP)) for day in sorted(evaluated))])
    output = {"path": str(path), "sha256": digest(path)}
    calculate_spec = {**spec, "provider_symbol": symbol, "symbol": symbol,
                      "series_mode": "etf", "price_basis": "adjusted_etf_close",
                      "adjustment_method": "qfq", "source_window_start": scope["start"]}
    calendar_file = Path(calculate_spec["calendar_csv"])
    if not calendar_file.is_absolute():
        calculate_spec["calendar_csv"] = str((PILOT / calendar_file).resolve())
    own = calculate({**calculate_spec, "source": "research_action_store",
                     "prices_csv": str(path.resolve())}, target)
    if own["calculation_status"] in {"UNAVAILABLE", "INVALID_DATA", "STALE"}:
        raise ValueError(f"HPR input unavailable: {symbol} {own['calculation_status']}")
    report = {
        "symbol": symbol, "window": [scope["start"], target], "rows": len(raw),
        "candidate": output, "hpr": {key: own[key] for key in (
            "hpr", "calculation_status", "data_quality_status", "n_observations",
            "expected_observations", "missing_dates")},
        "comparisons": {},
    }
    for provider, reference in references.items():
        report["comparisons"][provider] = {
            "price": compare(evaluated, reference, target),
            "hpr": legacy.hpr_comparison(out, calculate_spec, target, evaluated,
                                         reference, calculate, provider),
        }
    return report, evaluated


def replay(out, profiles, facts, pilot):
    related = defaultdict(list)
    for row in facts:
        related[row["symbol"]].append(row)
    reference_manifest = read_json(PILOT / "manifest.json")
    backfill_manifest = read_json(BACKFILL / "manifest.json")
    specs = {row["provider_symbol"]: row for row in reference_manifest["instruments"]}
    with (PILOT / "sessions.csv").open(newline="") as stream:
        sessions = [row["trade_date"] for row in csv.DictReader(stream)]
    verify(PILOT / "sessions.csv", reference_manifest["calendar"]["csv_sha256"])
    verify(BACKFILL / "sessions.csv", backfill_manifest["calendar"]["csv_sha256"])
    previous = dict(zip(sessions[1:], sessions))
    v1 = transport_at(V1)
    raw_transport = transport_at(SEMANTICS)
    hpr = legacy.load_hpr()
    folder = out / "adjusted_pilot"
    folder.mkdir(exist_ok=True)
    reports = []
    for symbol, scope in pilot.items():
        base = {"symbol": symbol, "status": "HISTORY_INCOMPLETE",
                "evidence_status": profiles[symbol]["status"]}
        if not profiles[symbol]["history_complete"]:
            reports.append(base)
            continue
        start, end = scope["start"], scope["end"]
        try:
            raw, raw_sources = legacy.read_tencent(SEMANTICS, raw_transport, symbol, "raw", "day", start, end)
            events = []
            for event in related[symbol]:
                effective = event["effective_date"]
                if start < effective <= end:
                    events.append(Action(effective, previous[effective], event["kind"],
                                                Decimal(event["cash_per_share"] or event["new_to_old_ratio"])))
            if not raw.keys() <= {day for day in sessions if start <= day <= end}:
                raise ValueError("unexpected_raw_session")
            lb = {}
            if symbol in specs and end == reference_manifest["as_of"]:
                ref_path = PILOT / specs[symbol]["prices_csv"]
                verify(ref_path, specs[symbol]["prices_sha256"])
                lb = {day: value for day, value in closes(ref_path, "trade_date").items()
                      if start <= day <= end}
            qfq, qfq_sources = legacy.read_tencent(V1, v1, symbol, "", "qfqday", start, end)
            calendar_base, manifest = ((PILOT, reference_manifest) if end == reference_manifest["as_of"]
                                       else (BACKFILL, backfill_manifest))
            calendar_spec = manifest["instruments"][0]
            spec = {"listing_date": scope["listing_date"], "listing_date_verified": True,
                    "calendar_csv": str((calendar_base / "sessions.csv").resolve()),
                    "calendar_start": calendar_spec["calendar_start"], "calendar_end": calendar_spec["calendar_end"],
                    "point_in_time_verified": False}
            report, _ = case_report(folder, symbol, scope, raw, events, spec,
                                    {"longbridge": lb, "tencent_explicit": qfq}, hpr)
            reports.append({**report, "status": "CALCULATED", "raw_sources": raw_sources,
                            "tencent_reference_sources": qfq_sources,
                            "longbridge_reference_sha256": specs[symbol]["prices_sha256"] if lb else None})
        except (KeyError, ValueError) as exc:
            reports.append({**base, "status": "PRICE_OR_EVENT_WINDOW_UNAVAILABLE",
                            "error": type(exc).__name__, "reason": str(exc)})
    return reports


def mixed_check(out):
    folder = out / "mixed_calibration"
    archive = transport_at(folder)
    if not archive or not transport_at(folder / "prices"):
        return {}, []
    docs = [archive[f"doc.{key}"] for key in ("1221889887", "1221893545", "1224818551")]
    summaries = []
    for doc in docs:
        raw = read_capture(folder, doc, parse_json=False)
        if raw is None:
            return {}, []
        text = (folder / doc["file"]).with_suffix(".bin.txt")
        summaries.append(text.read_text())
    joint_terms = cash_terms(summaries[0])
    cash_only = cash_terms(summaries[2])
    fixed = re.sub(r"\s+", "", summaries[0])
    split = re.sub(r"\s+", "", summaries[1])
    if (joint_terms != ("2024-12-02", "0.1292") or cash_only != ("2025-12-08", "0.0376")
            or "每1份基金份额拆为2.5份" not in split
            or "实施拆分业务后的基金份额" not in fixed):
        raise ValueError("joint event terms differ from archived issuer notices")
    symbol = "159922.SZ"
    scope = {"start": "2024-11-29", "end": "2026-11-30"}
    actions = [Action("2024-12-02", "2024-11-29", "split", Decimal("2.5")),
               Action("2024-12-02", "2024-11-29", "cash", Decimal(joint_terms[1])),
               Action("2025-12-08", "2025-12-05", "cash", Decimal(cash_only[1]))]
    terms = [(actions[0], docs[1]), (actions[1], docs[0]), (actions[2], docs[2])]
    facts = []
    for action, doc in terms:
        facts.append({"symbol": symbol, "kind": action.kind, "effective_date": action.effective,
                      "announcement_date": notice_date({"adjunctUrl": doc["url"]}),
                      "new_to_old_ratio": str(action.amount) if action.kind == "split" else None,
                      "cash_per_share": str(action.amount) if action.kind == "cash" else None,
                      "source": "fund_manager_via_cninfo", "url": doc["url"],
                      "document": str(folder / doc["file"]), "sha256": doc["sha256"],
                      "joint_order": ["split", "cash"] if action.effective == "2024-12-02" else None,
                      "cash_unit": "post_split_share" if action.effective == "2024-12-02" and action.kind == "cash" else None})
    raw_dir = folder / "prices"
    raw, raw_sources = legacy.read_tencent(raw_dir, transport_at(raw_dir), symbol, "raw", "day",
                                           scope["start"], scope["end"])
    explicit, qfq_sources = legacy.read_tencent(V1, transport_at(V1), symbol, "", "qfqday",
                                                scope["start"], scope["end"])
    spec = next(row for row in read_json(PILOT / "manifest.json")["instruments"]
                if row["provider_symbol"] == symbol)
    ref_path = PILOT / spec["prices_csv"]
    verify(ref_path, spec["prices_sha256"])
    lb = closes(ref_path, "trade_date")
    report, good = case_report(folder, symbol, scope, raw, actions, spec,
                               {"longbridge": lb, "tencent_explicit": explicit}, legacy.load_hpr(),
                               joint={"2024-12-02": ("split", "cash")})
    wrong = rows_for_close(adjust_affine(raw, actions, scope["end"],
                                               same_day_order={"2024-12-02": ("cash", "split")}))
    pre = "2024-11-29"
    report.update(raw_sources=raw_sources, tencent_reference_sources=qfq_sources,
                  calibration_scope="issuer_terms_for_named_events",
                  pre_event_day=pre, pre_event_raw=str(raw[pre]), correct_pre_event=str(good[pre]),
                  reversed_pre_event=str(wrong[pre]), tencent_pre_event_qfq=str(explicit[pre]),
                  difference_in_pre_event_close=str(wrong[pre] - good[pre]))
    write_json(folder / "receipt.json", report)
    return report, facts


def checks(reports):
    usable = [row for row in reports if row["status"] == "CALCULATED"]
    counts = {"calculated": len(usable), "full_price_coverage": sum(not r["hpr"]["missing_dates"] for r in usable)}
    for provider in ("longbridge", "tencent_explicit"):
        prices = [row["comparisons"][provider]["price"] for row in usable]
        hprs = [row["comparisons"][provider]["hpr"] for row in usable]
        overlap = sum(row["overlap"] for row in prices)
        exact = sum(row["exact_after_tick_rounding"] for row in prices)
        hpr_deltas = [row["engine_at_quote_precision"]["delta_vs_reference"] for row in hprs
                      if row.get("engine_at_quote_precision", {}).get("delta_vs_reference") is not None]
        counts[provider] = {"symbols_compared": sum(row["overlap"] > 0 for row in prices),
                            "overlap": overlap, "matches": exact, "price_match_rate": exact / overlap if overlap else None,
                            "hpr_finite_pairs": len(hpr_deltas), "hpr_max_abs_delta": max(map(abs, hpr_deltas), default=None)}
    return counts


def run(out):
    profiles, facts, pilot, signature, transport, search, candidates = assemble(out)
    mixed, witnesses = mixed_check(out)
    for fact in witnesses:
        profile = profiles[fact["symbol"]]
        profile.update(status="CONFIRMED_ACTION", event_count=profile["event_count"] + 1)
        facts.append(fact)
    reports = replay(out, profiles, facts, pilot)
    for fact in facts:
        profile = profiles[fact["symbol"]]
        start, end = profile["coverage_start"], profile["coverage_end"]
        if fact["symbol"] in legacy.SPLIT_WINDOWS:
            start, end = legacy.SPLIT_WINDOWS[fact["symbol"]]
        fact.update(coverage_start=start, coverage_end=end, history_complete=profile["history_complete"])
        fact["evidence_summary"] = (
            f"{fact['effective_date']} 每份现金 {fact['cash_per_share']} CNY"
            if fact["kind"] == "cash"
            else f"{fact['effective_date']} 新份额/旧份额 = {fact['new_to_old_ratio']}")
    rows = [profiles[symbol] for symbol in pilot]
    status = dict(Counter(row["status"] for row in rows))
    evidence = sum(row["history_complete"] for row in rows)
    metrics = {"master_symbols": len(profiles), "pilot_symbols": len(pilot), "pilot_status_counts": status,
               "pilot_status_coverage": sum(row["status"] != "HISTORY_INCOMPLETE" for row in rows) / len(rows),
               "pilot_evidence_complete": evidence, "pilot_evidence_complete_rate": evidence / len(rows),
               "pilot_with_confirmed_action": sum(row["status"] == "CONFIRMED_ACTION" for row in rows),
               "pilot_with_action_in_price_window": sum(row["applicable_event_count"] > 0 for row in rows),
               "master_status_counts": dict(Counter(row["status"] for row in profiles.values())),
               "official_events": len(facts), "events_by_kind": dict(Counter(row["kind"] for row in facts)),
               "market_search_matched_candidates": candidates, **checks(reports)}
    metrics["pilot_recomputation_rate"] = metrics["calculated"] / len(pilot)
    artifacts = {}
    for name, data in (("events", facts), ("coverage", list(profiles.values())), ("recomputation", reports)):
        path = out / f"{name}.json"
        write_json(path, data)
        artifacts[name] = {"file": path.name, "sha256": digest(path)}
    receipt = {"version": "0.1", "status": "RESEARCH_ONLY", "metrics": metrics, "artifacts": artifacts,
               "inputs": signature, "official_market_search": search,
               "request_evidence": {mode: {"attempts": len(history),
                       "http_status_counts": dict(Counter(str(a["http_status"]) for a in history.values())),
                       "elapsed_http_seconds": round(sum(a["elapsed_seconds"] for a in history.values()), 3),
                       "raw_bytes": sum(a.get("bytes", 0) for a in history.values()),
                       "sha256": digest(out / mode / "transport.json") if history else None}
                       for mode, history in transport.items()},
               "mixed_calibration": mixed}
    write_json(out / "receipt.json", receipt)
    print(metrics)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--collect", choices=("official", "indexed", "sse", "discovery"))
    arguments = parser.parse_args()
    root = arguments.out / arguments.collect if arguments.collect else arguments.out
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if arguments.collect:
            collect(root, arguments.collect)
        else:
            run(root)
