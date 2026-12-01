"""Tencent ETF validation only. Run from the repository root with python -m."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import fcntl
import hashlib
import inspect
import json
from pathlib import Path
from statistics import median, quantiles
import time
from uuid import uuid4

import akshare
import requests

from src.market_facts.etf_adjusted_build import digest, write_csv
from src.market_facts.etf_adjusted_collect import RequestBudget, now, write_json
from src.market_facts.etf_adjusted_plan import canonical

VERSION = "1.18.62"
ENDPOINT = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
FIELDS = ("day", "hfqday", "qfqday")
STORE = Path("data/sources/etf_adjusted/v1.1")
PILOT = STORE / "pilot/20261130/pr2-e2b8029"
BACKFILL = STORE / "backfill/20261127/p33-official-01"
LEGACY = Path("data/audits/tencent_etf_demo")
EVENT_AUDIT = Path("data/audits/etf_adjusted_pilot/pr2-e2b8029/verification.json")


def read_json(path):
    return json.loads(path.read_bytes())


def closes(path, date_field):
    with path.open(newline="", encoding="utf-8-sig") as stream:
        return {row[date_field]: Decimal(row["close"]) for row in csv.DictReader(stream)}


def verify(path, sha256):
    if digest(path) != sha256:
        raise ValueError(f"SHA-256 mismatch: {path}")


def build_plan():
    pilot_path = PILOT / "manifest.json"
    backfill_path = BACKFILL / "manifest.json"
    pilot, backfill = map(read_json, (pilot_path, backfill_path))
    pilot_plan = PILOT / "plan.json"
    roster_path = BACKFILL / "plan.json"
    old_path = LEGACY / "20261127/receipt.json"
    old = read_json(old_path)
    verify(backfill_path, old["reference_manifest_sha256"])
    baseline = {row["provider_symbol"]: row for row in backfill["instruments"]}
    legacy_symbols = {row["symbol"] for row in old["results"]}
    if (old["status"] != "ALL_MATCH_REFERENCE" or len(baseline) != 76
            or len(old["results"]) != 76 or legacy_symbols != baseline.keys()):
        raise ValueError("the legacy receipt does not cover the 76-symbol baseline")
    for row in old["results"]:
        saved = old_path.parent / row["file"]
        spec = baseline[row["symbol"]]
        ref = BACKFILL / spec["prices_csv"]
        verify(saved, row["sha256"])
        verify(ref, spec["prices_sha256"])
        if row["status"] != "EXACT_MATCH" or closes(saved, "date") != closes(ref, "trade_date"):
            raise ValueError(f"legacy comparison mismatch: {row['symbol']}")

    pilot_specs = {row["provider_symbol"]: row for row in pilot["instruments"]}
    for path, manifest in ((pilot_plan, pilot), (roster_path, backfill)):
        if hashlib.sha256(canonical(read_json(path))).hexdigest() != manifest["plan_sha256"]:
            raise ValueError(f"plan SHA-256 mismatch: {path}")
    strata = read_json(pilot_plan)["instruments"]
    if len(strata) != 30 or {row["provider_symbol"] for row in strata} != pilot_specs.keys():
        raise ValueError("P3.1 plan and reference manifest must cover the same 30 symbols")
    items = []
    for row in strata:
        spec = pilot_specs[row["provider_symbol"]]
        if (spec["source"], spec["adjustment_method"], spec["source_window_end"]) != (
                "longbridge", "qfq", pilot["as_of"]):
            raise ValueError(f"pilot basis mismatch: {spec['provider_symbol']}")
        ref = PILOT / spec["prices_csv"]
        verify(ref, spec["prices_sha256"])
        items.append({**row, "cohort": "pilot", "start": spec["source_window_start"],
                      "end": pilot["as_of"], "reference": str(ref),
                      "reference_sha256": spec["prices_sha256"]})

    roster = read_json(roster_path)
    exclude = baseline.keys() | pilot_specs.keys()
    for exchange in ("SH", "SZ"):
        eligible = [row for row in roster["records"]
                    if row["provider_symbol"].endswith("." + exchange)
                    and row["provider_symbol"] not in exclude]
        eligible.sort(key=lambda row: hashlib.sha256(
            ("Tencent ETF V1.0:" + row["provider_symbol"]).encode()).hexdigest())
        if len(eligible) < 50:
            raise ValueError(f"fewer than 50 eligible stability-test symbols for {exchange}")
        for row in eligible[:50]:
            items.append({**row, "cohort": "stability",
                          "start": max(row["listing_date"], roster["window_start"]),
                          "end": roster["target"]})

    calendars = {}
    for batch, manifest in ((PILOT, pilot), (BACKFILL, backfill)):
        path = batch / "sessions.csv"
        verify(path, manifest["calendar"]["csv_sha256"])
        calendars[manifest["as_of"]] = str(path)
    ak_module = Path(inspect.getfile(akshare.stock_zh_a_hist_tx))
    return {"version": "1.0", "akshare_version": VERSION, "akshare_module_sha256": digest(ak_module),
            "request_adjustment": "qfq", "calendars": calendars,
            "inputs": {str(path): digest(path) for path in
                       (pilot_path, backfill_path, pilot_plan, roster_path, old_path,
                        *(Path(s) for s in calendars.values()))},
            "legacy": {"receipt": str(old_path), "symbols": 76,
                       "matched_closes": sum(row["exact_close_matches"] for row in old["results"]),
                       "response_adjustment_verified": False},
            "items": items}


def decode(body, tx_symbol):
    payload = body.split("=", 1)[1].strip().rstrip(";")
    try:
        envelope = json.loads(payload)
    except json.JSONDecodeError:
        module = inspect.getmodule(akshare.stock_zh_a_hist_tx)
        envelope = module.demjson.decode(payload)
    code = envelope.get("code")
    if code != 0:
        raise ValueError(f"Tencent response code {code!r}")
    payload = envelope["data"][tx_symbol]
    if not isinstance(payload, dict):
        raise ValueError("invalid payload")
    fields = {key: payload[key] for key in FIELDS if key in payload}
    if any(not isinstance(rows, list) for rows in fields.values()):
        raise ValueError("invalid price field")
    return fields


def fetch(out, session, budget, segment, attempts, transport):
    history = transport.setdefault(segment["id"], [])
    if history and history[-1]["status"] == "OK":
        previous = history[-1]
        if previous["params"] != segment["params"]:
            raise ValueError(f"cached request parameters changed: {segment['id']}")
        path = out / previous["response"]
        if not path.resolve().is_relative_to(out.resolve()):
            raise ValueError(f"cached response is outside the run directory: {path}")
        verify(path, previous["sha256"])
        return decode(path.read_text(), segment["symbol"])
    for retry in range(attempts):
        if budget.blocked():
            return None
        if retry:
            time.sleep(2 ** retry)
        budget.take()
        started = time.monotonic()
        audit = {"http_status": None, "status": "ERROR", "started_at": now().isoformat(),
                 "params": segment["params"]}
        fields = None
        try:
            response = session.get(ENDPOINT, params=segment["params"], timeout=(5, 15))
            audit["http_status"] = response.status_code
            audit["elapsed_seconds"] = round(time.monotonic() - started, 3)
            path = out / "raw" / f"{segment['id']}.{uuid4().hex}.txt"
            path.write_bytes(response.content)
            audit.update(response=str(path.relative_to(out)), sha256=digest(path))
            if response.status_code in (403, 429):
                audit["retry_after"] = response.headers.get("Retry-After")
                budget.stop_reason = f"HTTP_{response.status_code}"
            if response.ok:
                fields = decode(response.text, segment["symbol"])
                audit["fields"] = {key: len(value) for key, value in fields.items()}
                audit["status"] = "OK"
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
            audit["error_type"] = type(exc).__name__
            if isinstance(exc, ValueError) and str(exc).startswith("Tencent response code "):
                audit["provider_error"] = str(exc)[:100]
        audit.setdefault("elapsed_seconds", round(time.monotonic() - started, 3))
        history.append(audit)
        write_json(out / "transport.json", transport)
        budget.record(audit["status"] == "OK")
        if audit["status"] == "OK":
            return fields
    return None


def segment_rows(raw_rows, start, end):
    prices = {}
    for row in raw_rows:
        day = date.fromisoformat(row[0]).isoformat()
        if not start <= day <= end:
            continue
        close = Decimal(row[2])
        if day in prices or not close.is_finite() or close <= 0:
            raise ValueError("invalid or duplicate close")
        prices[day] = close
    return prices


def evidence(item, sessions, by_field, ref):
    expected = {d for d in sessions if item["start"] <= d <= item["end"]}
    observed = set().union(*(prices.keys() for prices in by_field.values()))
    qfq = by_field["qfqday"]
    overlap = qfq.keys() & ref.keys()
    matching = sum(qfq[d] == ref[d] for d in overlap)
    diagnostics = {}
    for field, prices in by_field.items():
        common = prices.keys() & ref.keys()
        diagnostics[field] = {"rows": len(prices), "matches": sum(prices[d] == ref[d] for d in common),
                              "overlap": len(common),
                              "max_abs_close_difference": str(max(abs(prices[d] - ref[d]) for d in common))
                              if common else None,
                              "target_close": str(prices[item["end"]]) if item["end"] in prices else None}
    result = {"expected_sessions": len(expected), "covered_sessions": len(expected & observed),
              "qfq_sessions": len(expected & qfq.keys()), "exact_qfq_closes": matching,
              "missing_dates": sorted(expected - observed), "extra_dates": sorted(observed - expected),
              "qfq_missing_dates": sorted(expected - qfq.keys()), "fields": diagnostics,
              "field_overlap_dates": sorted((by_field["day"].keys() | by_field["hfqday"].keys()) & qfq.keys()),
              "target_present": item["end"] in observed,
              "qfq_matches_reference": bool(ref) and qfq.keys() == ref.keys() and matching == len(ref),
              "first_observed": min(observed, default=None),
              "first_reference": min(ref, default=None)}
    if item.get("event_date"):
        event = item["event_date"]
        near = [d for d in sessions if d < event][-3:] + [d for d in sessions if d >= event][:4]
        result["event_window"] = [
            {"date": d, "longbridge": str(ref[d]) if d in ref else None,
             "tencent": {key: str(values[d]) for key, values in by_field.items() if d in values}}
            for d in near]
    return result


def validate_item(out, session, budget, item, sessions, attempts, transport):
    symbol = item["provider_symbol"]
    code, market = symbol.split(".")
    tx_symbol = market.lower() + code
    by_field = {key: {} for key in FIELDS}
    request_ids = []
    expected_sessions = sum(item["start"] <= day <= item["end"] for day in sessions)
    for year in range(int(item["start"][:4]), int(item["end"][:4]) + 1):
        first, last = max(item["start"], f"{year}-01-01"), min(item["end"], f"{year}-12-31")
        segment = {"id": f"{symbol}.{year}", "symbol": tx_symbol,
                   "params": {"_var": f"kline_dayqfq{year}",
                              "param": f"{tx_symbol},day,{first},{last},640,qfq"}}
        request_ids.append(segment["id"])
        fields = fetch(out, session, budget, segment, attempts, transport)
        if fields is None:
            return {**item, "status": "COLLECTION_INCOMPLETE", "requests": request_ids,
                    "expected_sessions": expected_sessions}
        try:
            for field, rows in fields.items():
                by_field[field].update(segment_rows(rows, first, last))
        except (ValueError, TypeError, IndexError, InvalidOperation):
            return {**item, "status": "INVALID_BARS", "requests": request_ids,
                    "expected_sessions": expected_sessions}
    ref = closes(Path(item["reference"]), "trade_date") if "reference" in item else {}
    result = evidence(item, sessions, by_field, ref)
    files = {}
    for field, prices in by_field.items():
        if prices:
            path = out / "series" / f"{symbol}.{field}.csv"
            write_csv(path, [("trade_date", "close"), *sorted(prices.items())])
            files[field] = {"path": str(path.relative_to(out)), "sha256": digest(path)}
    return {**item, **result, "files": files, "requests": request_ids, "status": "COLLECTED"}


def audit_events(results, prior):
    audits = {}
    for row in results:
        if not row.get("event_window"):
            continue
        symbol = row["provider_symbol"]
        archived = prior[symbol]
        if (archived["event_date"], archived["primary_stratum"], archived["evidence"]) != (
                row["event_date"], row["primary_stratum"], row["stratum_evidence"]):
            raise ValueError(f"P3.1 event evidence does not match the frozen plan: {symbol}")
        before, after = archived["dates"]
        window = {point["date"]: point for point in row["event_window"]}
        match = all(d in window and window[d]["longbridge"] is not None
                    and "qfqday" in window[d]["tencent"]
                    and Decimal(window[d]["tencent"]["qfqday"]) == Decimal(window[d]["longbridge"])
                    for d in (before, after))
        audits[symbol] = {
            "event_type": row["primary_stratum"], "effective_pair": [before, after],
            "current_qfq_pair_matches_longbridge": match,
            "current_event_day_fields": list(window[row["event_date"]]["tencent"])
            if row["event_date"] in window else [],
            "archived_tencent_field": archived["tencent_qfq_returned_key"],
            "archived_event_return_within_quote_rounding":
                archived.get("implied_return_inside_adjusted_rounding_bounds"),
            "evidence": row["stratum_evidence"],
        }
    return audits


def summarize(plan, results, transport, stop):
    cohorts = {}
    for cohort in ("pilot", "stability"):
        items = [row for row in results if row["cohort"] == cohort]
        done = [row for row in items if row["status"] == "COLLECTED"]
        attempts = [attempt for row in items for key in row["requests"] for attempt in transport.get(key, [])]
        elapsed = [attempt["elapsed_seconds"] for attempt in attempts]
        request_starts = [datetime.fromisoformat(attempt["started_at"]) for attempt in attempts]
        request_ends = [start + timedelta(seconds=seconds)
                        for start, seconds in zip(request_starts, elapsed)]
        expected = sum(row["expected_sessions"] for row in items)
        covered = sum(row["covered_sessions"] for row in done)
        qfq = sum(row["qfq_sessions"] for row in done)
        cohorts[cohort] = {
            "symbols": len(items), "status_counts": dict(Counter(row["status"] for row in items)),
            "target_present": sum(row["target_present"] for row in done),
            "complete_session_symbols": sum(not row["missing_dates"] and not row["extra_dates"]
                                            for row in done),
            "complete_qfq_symbols": sum(not row["qfq_missing_dates"] and not row["extra_dates"]
                                        for row in done),
            "http_attempts": len(attempts), "api_successes": sum(a["status"] == "OK" for a in attempts),
            "api_success_rate": sum(a["status"] == "OK" for a in attempts) / len(attempts) if attempts else None,
            "http_status_counts": dict(Counter(str(a["http_status"]) for a in attempts)),
            "response_field_counts": dict(Counter(key for a in attempts for key in a.get("fields", {}))),
            "access_limit_responses": sum(a["http_status"] in (403, 429) for a in attempts),
            "retries": sum(max(0, len(transport.get(key, [])) - 1) for row in items for key in row["requests"]),
            "median_seconds": median(elapsed) if elapsed else None,
            "p95_seconds": quantiles(elapsed, n=20, method="inclusive")[18] if len(elapsed) > 1 else None,
            "max_seconds": max(elapsed, default=None),
            "elapsed_batch_seconds": round((max(request_ends) - min(request_starts)).total_seconds(), 3)
            if request_starts else None,
            "expected_sessions": expected, "covered_sessions": covered, "qfq_sessions": qfq,
            "session_coverage": covered / expected if expected else None,
            "qfq_coverage": qfq / expected if expected else None,
            "qfq_matches_reference": sum(row["qfq_matches_reference"] for row in done),
        }
    clean = all(row["status"] == "COLLECTED" and not row["extra_dates"]
                and not row["qfq_missing_dates"] and not row["field_overlap_dates"]
                for row in results)
    comparisons = cohorts["pilot"]["qfq_matches_reference"] == 30
    passed = len(results) == len(plan["items"]) and clean and comparisons and stop is None
    return {"status": "PASS" if passed else "REVIEW_REQUIRED", "stop_reason": stop,
            "legacy": plan["legacy"], "cohorts": cohorts, "results": results,
            "finished_at": now().isoformat()}


def run(out, interval, attempts, max_requests):
    if akshare.__version__ != VERSION:
        raise ValueError(f"AKShare {VERSION} required")
    plan = build_plan()
    prior = read_json(EVENT_AUDIT)
    verify(PILOT / "manifest.json", prior["candidate_manifest_sha256"])
    out.mkdir(parents=True, exist_ok=True)
    with (out / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        plan_path = out / "plan.json"
        if plan_path.exists() and read_json(plan_path) != plan:
            raise ValueError("validation plan or inputs changed; use a new directory")
        write_json(plan_path, plan)
        for name in ("raw", "series"):
            (out / name).mkdir(exist_ok=True)
        transport_path = out / "transport.json"
        transport = read_json(transport_path) if transport_path.exists() else {}
        budget = RequestBudget(max_requests, interval, 5)
        calendars = {}
        for end, path in plan["calendars"].items():
            with Path(path).open(newline="") as stream:
                calendars[end] = [row["trade_date"] for row in csv.DictReader(stream)]
        results = []
        started = now().isoformat()
        with requests.Session() as session:
            for item in plan["items"]:
                sessions = calendars[item["end"]]
                if budget.blocked():
                    row = {**item, "status": "NOT_ATTEMPTED", "requests": [],
                           "expected_sessions": sum(item["start"] <= day <= item["end"] for day in sessions)}
                else:
                    row = validate_item(out, session, budget, item, sessions, attempts, transport)
                results.append(row)
                print(row["cohort"], row["provider_symbol"], row["status"], flush=True)
        report = summarize(plan, results, transport, budget.blocked())
        events = audit_events(results, prior["events"])
        if (len(events) != 10 or any(not event["current_qfq_pair_matches_longbridge"]
                                     or event["archived_event_return_within_quote_rounding"] is False
                                     for event in events.values())):
            report["status"] = "REVIEW_REQUIRED"
        report["event_audit"] = {"reference": str(EVENT_AUDIT), "sha256": digest(EVENT_AUDIT),
                                 "results": events}
        report.update(started_at=started, request_interval_seconds=interval,
                      max_attempts_per_segment=attempts, request_budget=max_requests,
                      requests_this_invocation=budget.count, endpoint=ENDPOINT,
                      adjustment_key="qfqday")
        report["plan_sha256"] = digest(plan_path)
        if transport_path.exists():
            report["transport_sha256"] = digest(transport_path)
        write_json(out / "receipt.json", report)
        print(json.dumps(report["cohorts"], ensure_ascii=False), flush=True)
        return 0 if report["status"] == "PASS" else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--max-requests", type=int, default=450)
    args = parser.parse_args()
    if args.attempts < 1:
        parser.error("--attempts must be positive")
    return run(args.out, args.interval, args.attempts, args.max_requests)


if __name__ == "__main__":
    raise SystemExit(main())
