"""P3.3-A watchlist adjusted price store validation/build CLI.

Reusable source, corporate-action and adjustment capabilities now live in
``src.market_facts.etf_adjusted``. This file keeps only the frozen watchlist
research build/diagnostics CLI and compatibility re-exports for historical
validation callers and tests.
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

from scripts.validation.validate_tencent_adjustment import response_rows as tencent_response_rows
from scripts.validation.validate_tencent_etf import closes, verify
from src.market_facts.etf_adjusted import (
    ACTION_TITLE,
    CNINFO_IDENTITY,
    CNINFO_INDEX,
    CN_HEADERS,
    HEADERS,
    MAX_CN_PAGES,
    MAX_SSE_PAGES,
    PAGE_SIZE,
    POLICY_TITLE,
    SSE_INDEX,
    SSE_PAGE_SIZE,
    SSE_REFERER,
    STATIC,
    TENCENT,
    TICK,
    DisclosureArchive,
    action_facts_for,
    announcement_date,
    checked_archive,
    choose_split_effective,
    cninfo_identity,
    cninfo_index,
    cninfo_page_payload,
    decode_json_capture,
    decode_tencent,
    digest,
    extract_pdf_text,
    fact_from_candidate,
    fact_from_candidate_without_prices,
    fetch_document,
    fetch_http,
    fetch_tencent,
    is_action_candidate,
    matches_joint_notice,
    notice_date_from_url,
    parse_cash_terms,
    parse_split_terms,
    price_attempt_ok,
    read_json,
    read_tencent_capture,
    replay_pdf_text,
    rows_to_closes,
    sha,
    sha256,
    sse_index,
    sse_payload,
    suspension_fact,
    suspension_status,
    tencent_params,
    tx_symbol,
    utc_now,
    verify_file,
    write_csv,
    write_json,
)
from src.market_facts.etf_adjusted import adjustment as engine
from src.market_facts.etf_adjusted.io import ROOT, rel
from src.market_facts.etf_adjusted.sources.pdf import PDF_TEXT as _PDF_TEXT
from src.market_facts.etf_watchlist import (
    WATCHLIST_STATUS,
    classify_original_gap,
    compare_metric_to_input,
    freeze_watchlist,
    metric_snapshot,
    read_json as read_watch_json,
)
from src.research.etf_watchlist_archive import (
    V01,
    V10,
    WATCHLIST_ARCHIVE,
    archive_contract,
    build_action_store,
    disclosure_window,
    load_suspension_evidence,
    load_watchlist,
    prepared,
    require_ledger_match,
    reused_event_index,
    verify_action_evidence,
)

OUT = WATCHLIST_ARCHIVE
CANDIDATE = ROOT / "data/sources/etf_adjusted/v1.1/watchlist/20261127-750k/p33a-watchlist-750k"
ROSTER_DIR = ROOT / "data/reference/etf_universe/20261127"
ROSTER = ROSTER_DIR / "roster.csv"
ROSTER_MANIFEST = ROSTER_DIR / "manifest.json"
SSE_LISTING = ROOT / "data/audits/etf_adjusted_backfill/listing_evidence_sse_official.csv"
PILOT = ROOT / "data/sources/etf_adjusted/v1.1/pilot/20261130/pr2-e2b8029"
BACKFILL = ROOT / "data/sources/etf_adjusted/v1.1/backfill/20261127/p33-official-01"
PDF_TEXT = _PDF_TEXT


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
    from src.common.indicators.hpr import calculate as hpr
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
