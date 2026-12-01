"""V1.1 replay and request-level Tencent adjustment semantics audit."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
import fcntl
import json
from pathlib import Path

import pandas as pd
import requests

from scripts.validation.validate_tencent_etf import (
    EVENT_AUDIT, PILOT, VERSION, akshare, closes, decode,
    digest, fetch, read_json, segment_rows, verify, write_json,
)
from src.market_facts.etf_adjusted_collect import RequestBudget

MODES = {"raw": "", "qfq": "qfq", "hfq": "hfq"}
COVERAGE_KEYS = ("EXPLICIT_QFQ", "VERIFIED_EQUIVALENT", "UNCONFIRMED", "PRICE_CONFLICT", "MISSING")
V1 = Path("data/audits/tencent_etf_validation/v1.0/20261130")
OUT = Path("data/audits/tencent_etf_validation/v1.1/20261130")
GAP_NOTICES = {
    ("159320.SZ", "2025-11-04"): ("2025-11-05", "https://www.gffunds.com.cn/jjgg/zdsj/202511/t20251105_419677.shtml"),
    ("159816.SZ", "2025-04-29"): ("2025-04-30", "https://pdf.dfcfw.com/pdf/H2_AN202504291664491143_1.pdf#page=5"),
    ("159972.SZ", "2026-09-28"): ("2026-09-29", "https://www.cfi.net.cn/p20260928000935.html"),
    ("159367.SZ", "2025-12-04"): ("2025-12-05", "https://www.chinaamc.com/upload/resources/file/2025/12/04/441818.pdf#page=2"),
    ("159240.SZ", "2026-04-14"): ("2026-04-15", "https://paper.cnstock.com/html/2026-04/15/content_2199971.htm"),
    ("159571.SZ", "2026-06-23"): ("2026-06-24", "https://static.cninfo.com.cn/finalpage/2026-05-25/1225326868.PDF#page=8"),
    ("159556.SZ", "2026-01-07"): (None, "https://epaper.cs.com.cn/zgzqb/images/2026-01/07/B035/zqB03507.pdf#page=1"),
}


def inputs():
    receipt = read_json(V1 / "receipt.json")
    for name in ("plan", "transport"):
        verify(V1 / f"{name}.json", receipt[f"{name}_sha256"])
    old = read_json(V1 / "transport.json")
    relevant = {}
    for key, attempts in old.items():
        attempt = attempts[-1]
        path = V1 / attempt["response"]
        verify(path, attempt["sha256"])
        if "day" in attempt["fields"]:
            relevant[key] = attempt
    return receipt, old, relevant


def tx_symbol(key):
    code, market, *_ = key.split(".")
    return market.lower() + code


def collect(out, relevant, interval, limit):
    out.mkdir(parents=True, exist_ok=True)
    (out / "raw").mkdir(exist_ok=True)
    signature = {key: row["sha256"] for key, row in relevant.items()}
    state = out / "source_requests.json"
    if state.exists() and read_json(state) != signature:
        raise ValueError("V1.0 requests changed; use a new audit directory")
    write_json(state, signature)
    transport_path = out / "transport.json"
    transport = read_json(transport_path) if transport_path.exists() else {}
    budget = RequestBudget(limit, interval, 5)
    with requests.Session() as session:
        for key, source in relevant.items():
            params = source["params"]["param"].split(",")
            for mode, adjustment in MODES.items():
                request_id = f"{key}.{mode}"
                params[-1] = adjustment
                segment = {"id": request_id, "symbol": tx_symbol(key),
                           "params": {"_var": f"kline_day{adjustment}", "param": ",".join(params)}}
                fetch(out, session, budget, segment, 3, transport)
                if budget.blocked():
                    print(budget.blocked(), flush=True)
                    return
            print(key, flush=True)


def collect_probes(out, kind, interval):
    directory = out / kind
    directory.mkdir(exist_ok=True)
    (directory / "raw").mkdir(exist_ok=True)
    path = directory / "transport.json"
    transport = read_json(path) if path.exists() else {}
    budget = RequestBudget(60, interval, 5)
    if kind == "anchor_controls":
        probes = []
        for symbol, event in read_json(EVENT_AUDIT)["events"].items():
            if event["primary_stratum"] == "suspension":
                continue
            before, after = event["dates"]
            for label, end in (("pre", before), ("post", after), ("target", "2026-11-30")):
                modes = ("qfq", "raw") if label == "target" else MODES
                probes.extend((f"{symbol}.{label}.{mode}", before, end, mode) for mode in modes)
    else:
        probes = []
        for gap in read_json(V1 / "gap_probes/receipt.json")["results"]:
            day = date.fromisoformat(gap["date"])
            start = (day - timedelta(days=3)).isoformat()
            end = (day + timedelta(days=3)).isoformat()
            probes.extend((f"{gap['symbol']}.{day}.{mode}", start, end, mode) for mode in MODES)
    with requests.Session() as session:
        for key, start, end, mode in probes:
            symbol = tx_symbol(key)
            adjustment = MODES[mode]
            segment = {"id": key, "symbol": symbol,
                       "params": {"_var": f"kline_day{adjustment}",
                                  "param": f"{symbol},day,{start},{end},30,{adjustment}"}}
            fetch(directory, session, budget, segment, 1, transport)
            if budget.blocked():
                break
    print(kind, budget.count, budget.blocked(), flush=True)


def response_rows(directory, key, attempt, start, end):
    path = directory / attempt["response"]
    verify(path, attempt["sha256"])
    parsed = decode(path.read_text(), tx_symbol(key))
    return {field: segment_rows(rows, start, end) for field, rows in parsed.items()}


def successful_attempt(transport, key):
    history = transport.get(key, [])
    return history[-1] if history and history[-1]["status"] == "OK" else None


def compare_day(archived, repeat, reference):
    """Compare prices without promoting a repeated unlabeled response."""
    counts = Counter()
    conflicts = {}
    for day, close in archived.items():
        qfq = repeat.get("qfq", {})
        observed = {
            "repeat_day": qfq.get("day", {}).get(day),
            "explicit_qfq": qfq.get("qfqday", {}).get(day),
            "longbridge": reference.get(day),
            "raw_day": repeat.get("raw", {}).get("day", {}).get(day),
        }
        mismatch = {key: str(value) for key, value in observed.items()
                    if value is not None and value != close}
        raw = observed["raw_day"]
        hfq = repeat.get("hfq", {})
        hfq_close = hfq.get("hfqday", hfq.get("day", {})).get(day)
        if raw is not None:
            counts["raw_compared"] += 1
            counts["differs_from_raw"] += raw != close
        if hfq_close is not None:
            counts["hfq_request_compared"] += 1
            counts["differs_from_hfq_request"] += hfq_close != close
        if all(value is not None and value == close
               for value in (raw, observed["repeat_day"], hfq_close)):
            counts["three_requests_same_close"] += 1
            counts["three_requests_and_longbridge_same_close"] += reference.get(day) == close
        counts["reference_compared"] += day in reference
        if mismatch:
            counts["PRICE_CONFLICT"] += 1
            conflicts[day] = {"v1_day": str(close), **mismatch}
        else:
            counts["UNCONFIRMED"] += 1
    return counts, conflicts


def audit_anchor(out, report, old):
    directory = out / "anchor_controls"
    path = directory / "transport.json"
    if not path.exists():
        return {}
    transport = read_json(path)
    records = {}
    for symbol, event in report["events"].items():
        if event["primary_stratum"] == "suspension":
            continue
        before, after = event["dates"]
        entries = {}
        for label in ("pre", "post", "target"):
            for mode in MODES:
                key = f"{symbol}.{label}.{mode}"
                attempt = successful_attempt(transport, key)
                if attempt is None:
                    continue
                rows = response_rows(directory, symbol, attempt, before,
                                     "2026-11-30" if label == "target" else after)
                scope = {before, after, "2026-11-30"}
                entries[f"{label}.{mode}"] = {
                    field: {day: str(close) for day, close in prices.items() if day in scope}
                    for field, prices in rows.items()
                }
        raw = entries.get("pre.raw", {}).get("day", {}).get(before)
        qfq = entries.get("pre.qfq", {}).get("qfqday", {}).get(before)
        post = entries.get("post.qfq", {}).get("qfqday", {}).get(before)
        archive_key = f"{symbol}.{before[:4]}"
        archived = response_rows(V1, archive_key, old[archive_key][-1], before, after)
        end = str(archived["qfqday"][before]) if before in archived.get("qfqday", {}) else None
        target = "2026-11-30"
        target_raw = entries.get("target.raw", {}).get("day", {}).get(target)
        target_qfq = entries.get("target.qfq", {}).get("qfqday", {}).get(target)
        records[symbol] = {
            "event": event["primary_stratum"], "dates": [before, after],
            "evidence": event["evidence"], "fields_and_closes": entries,
            "pre_end_already_adjusted": raw is not None and qfq is not None and qfq != raw,
            "same_pre_event_close_across_ends": qfq is not None and qfq == post == end,
            "archived_qfq_before": end,
            "target_close_matches_raw": target_raw is not None and target_qfq == target_raw,
        }
    return {"transport_sha256": digest(path), "records": records}


def audit_gaps(out):
    directory = out / "gap_checks"
    path = directory / "transport.json"
    if not path.exists():
        return {}
    transport = read_json(path)
    v1_gaps = V1 / "gap_probes"
    legacy = read_json(v1_gaps / "transport.json")
    sina_dir = out / "sina_gap_checks"
    sina_path = sina_dir / "receipt.json"
    sina = read_json(sina_path) if sina_path.exists() else {}
    for attempt in sina.values():
        if attempt.get("path"):
            verify(sina_dir / attempt["path"], attempt["sha256"])
    checkpoint = read_json(PILOT / "manifest.json")
    specs = {item["provider_symbol"]: item for item in checkpoint["instruments"]}
    rows = []
    for gap in read_json(v1_gaps / "receipt.json")["results"]:
        symbol, day = gap["symbol"], gap["date"]
        key = f"{symbol}.{day}"
        old = successful_attempt(legacy, key)
        narrow = response_rows(v1_gaps, key, old, day, day) if old is not None else {}
        if any(narrow.values()):
            raise ValueError(f"V1.0 single-date gap response contains the requested date: {key}")
        nearby = {}
        for mode in MODES:
            attempt = successful_attempt(transport, f"{key}.{mode}")
            if attempt is not None:
                nearby[mode] = {field: str(prices[day]) for field, prices in
                                response_rows(directory, key, attempt, day, day).items()
                                if day in prices}
        code = symbol.split(".")[0]
        path_etf = Path("data/sources/etf_em_sina/raw") / f"{code}.parquet"
        other = {}
        if path_etf.exists():
            frame = pd.read_parquet(path_etf)
            dates = pd.to_datetime(frame["date"]).dt.strftime("%Y-%m-%d")
            found = frame[dates == day]
            other = {"path": str(path_etf), "sha256": digest(path_etf),
                     "day_rows": len(found), "window": [dates.min(), dates.max()],
                     "providers": sorted(frame["price_provider"].dropna().unique().tolist()),
                     "positive_volume": bool((found["volume"] > 0).any())}
        raw_longbridge = []
        for capture in specs.get(symbol, {}).get("captures", []):
            raw_file = PILOT / capture["response"]
            verify(raw_file, capture["sha256"])
            envelope = read_json(raw_file)
            for row in json.loads(envelope["content"][0]["text"]):
                if row["timestamp"].startswith(day):
                    raw_longbridge.append({"path": str(raw_file), "sha256": capture["sha256"],
                                           **{field: row[field] for field in ("close", "volume", "turnover")}})
        resumes, notice = GAP_NOTICES.get((symbol, day), (None, None))
        positive_lb = any(Decimal(row["volume"]) > 0 for row in raw_longbridge)
        sina_bar = sina.get(symbol, {}).get("dates", {}).get(day)
        positive_other = other.get("positive_volume") or (sina_bar and Decimal(str(sina_bar["volume"])) > 0)
        if any(nearby.values()):
            status = "FOUND_ON_REQUERY"
        elif resumes and resumes > day:
            status = "OFFICIAL_SUSPENSION_EVIDENCE_CONFLICT" if positive_lb else "OFFICIAL_FULL_DAY_SUSPENSION"
        elif positive_other:
            status = "TENCENT_OMISSION_WITH_INDEPENDENT_TRADE"
        elif notice:
            status = "SUSPENSION_NOTICE_RESUMPTION_UNCONFIRMED"
        else:
            status = "CAUSE_UNRESOLVED"
        rows.append({**gap, "status": status, "official_notice": notice, "resume_date": resumes,
                     "tencent_nearby": nearby, "sina_day": sina_bar,
                     "v1_exact_day_response_sha256": old["sha256"] if old else None,
                     "etf_em_sina": other, "longbridge": raw_longbridge})
    return {"transport_sha256": digest(path), "summary": dict(Counter(row["status"] for row in rows)),
            "sina_receipt_sha256": digest(sina_path) if sina_path.exists() else None,
            "results": rows}


def analyze(out, receipt, old, relevant):
    plan = read_json(V1 / "plan.json")
    transport_path = out / "transport.json"
    transport = read_json(transport_path)
    items = {row["provider_symbol"]: row for row in plan["items"]}
    if len(items) != 130:
        raise ValueError("expected the frozen 130-symbol cohort")
    totals = defaultdict(Counter)
    records = []
    for key, attempts in old.items():
        symbol, year = key.rsplit(".", 1)
        item = items[symbol]
        groups = totals[item["cohort"]]
        _, _, start, end, _, _ = attempts[-1]["params"]["param"].split(",")
        archived = response_rows(V1, key, attempts[-1], start, end)
        explicit = archived.get("qfqday", {})
        groups["EXPLICIT_QFQ"] += len(explicit)
        if key not in relevant:
            continue
        # Same-day dual fields remain explicit-field observations for coverage.
        day_only = {day: close for day, close in archived["day"].items() if day not in explicit}
        repeat = {}
        for mode in MODES:
            attempt = successful_attempt(transport, f"{key}.{mode}")
            if attempt is not None:
                repeat[mode] = response_rows(out, f"{key}.{mode}", attempt, start, end)
        reference = {}
        if item.get("reference"):
            ref = Path(item["reference"])
            verify(ref, item["reference_sha256"])
            reference = closes(ref, "trade_date")
        counts, conflicts = compare_day(day_only, repeat, reference)
        groups.update(counts)
        records.append({"symbol": symbol, "year": year, "cohort": item["cohort"],
                        "start": start, "end": end, "day_rows": len(day_only),
                        "response_fields": {mode: {field: len(values) for field, values in fields.items()}
                                            for mode, fields in repeat.items()},
                        "counts": dict(counts), "price_conflicts": conflicts})
    coverage = {}
    for cohort, v1 in receipt["cohorts"].items():
        counts = totals[cohort]
        for key in COVERAGE_KEYS:
            counts.setdefault(key, 0)
        counts["MISSING"] = v1["expected_sessions"] - sum(counts[key] for key in COVERAGE_KEYS[:-1])
        if counts["MISSING"] != v1["expected_sessions"] - v1["covered_sessions"]:
            raise ValueError(f"V1.0 session denominator changed: {cohort}")
        coverage[cohort] = {"expected_sessions": v1["expected_sessions"], **counts,
                            "rates": {key: counts[key] / v1["expected_sessions"] for key in COVERAGE_KEYS}}
    denominator = sum(row["expected_sessions"] for row in coverage.values())
    combined = {key: sum(row[key] for row in coverage.values()) for key in COVERAGE_KEYS}
    coverage["all"] = {"expected_sessions": denominator, **combined,
                       "rates": {key: value / denominator for key, value in combined.items()}}
    event_path = Path(receipt["event_audit"]["reference"])
    verify(event_path, receipt["event_audit"]["sha256"])
    attempts = [attempt for history in transport.values() for attempt in history]
    missing_requests = sorted(f"{key}.{mode}" for key in relevant for mode in MODES
                              if successful_attempt(transport, f"{key}.{mode}") is None)
    result = {
        "status": "REVIEW_REQUIRED", "symbols": len(items),
        "day_symbols": len({key.rsplit(".", 1)[0] for key in relevant}),
        "day_segments": len(relevant), "v1_receipt_sha256": digest(V1 / "receipt.json"),
        "transport_sha256": digest(transport_path), "event_evidence_sha256": digest(event_path),
        "requested_modes": MODES, "attempts": len(attempts),
        "http_statuses": dict(Counter(str(row["http_status"]) for row in attempts)),
        "retries": sum(len(rows) - 1 for rows in transport.values()),
        "missing_requests": missing_requests, "coverage": coverage,
        "anchor_controls": audit_anchor(out, read_json(event_path), old),
        "gap_checks": audit_gaps(out), "segments": records,
    }
    write_json(out / "receipt.json", result)
    print(coverage, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--collect", action="store_true")
    action.add_argument("--probe", choices=("anchor_controls", "gap_checks"))
    parser.add_argument("--interval", type=float, default=0.75)
    parser.add_argument("--limit", type=int, default=700)
    args = parser.parse_args()
    if akshare.__version__ != VERSION:
        raise ValueError(f"AKShare {VERSION} required")
    receipt, old, relevant = inputs()
    args.out.mkdir(parents=True, exist_ok=True)
    lock_name = f".{args.probe}.lock" if args.probe else ".lock"
    with (args.out / lock_name).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.collect:
            collect(args.out, relevant, args.interval, args.limit)
        elif args.probe:
            collect_probes(args.out, args.probe, args.interval)
        else:
            analyze(args.out, receipt, old, relevant)


if __name__ == "__main__":
    main()
