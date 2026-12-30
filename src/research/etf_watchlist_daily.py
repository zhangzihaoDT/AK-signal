"""Dated, resumable daily ETF watchlist acquisition and publication."""
from __future__ import annotations

import argparse
from src.research import etf_watchlist_delivery as delivery
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from hashlib import sha256
import json
import fcntl
import os
from pathlib import Path
import re
import shutil
import time
from time import monotonic
from uuid import uuid4
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from src.market_facts import etf_adjusted as store
from src.market_facts.etf_adjusted import (
    DisclosureArchive,
    checked_archive,
    suspension_fact,
    suspension_status,
)
from src.research.etf_watchlist_archive import (
    WATCHLIST_ARCHIVE,
    load_suspension_evidence,
    load_watchlist,
    verify_action_evidence,
)
from src.common.watchlist_runtime import PATHS, check_capture, physical, lock_file
from src.common.batch_release import atomic_json, fingerprint, now
from src.common.indicators.hpr import ENGINE_VERSION as HPR_ENGINE_VERSION
from src.market_facts.calendar import SessionCalendar
from src.market_facts.etf_adjusted import (
    WATCHLIST_COLLECTION_VERSION, WATCHLIST_DATASET, WATCHLIST_PIPELINE_VERSION,
    read_watchlist_adjusted_batch,
)
from src.market_facts.etf_adjusted_build import write_csv
from src.market_facts.etf_watchlist import metric_snapshot
from src.research.etf_watchlist_hpr import (
    HPR_CALCULABLE,
    add_hpr_columns,
    calculate_hpr_history,
    load_hpr,
)

ROOT = store.ROOT
BASE_DATE = date(2026, 11, 27)
BASE_MANIFEST = PATHS.delivery / "data/sources/etf_adjusted/v1.1/watchlist/20261127-750k/p33a-watchlist-750k/manifest.json"
BASE_SHA256 = "e91482afc930115d968095209696cef743c74a7b6d91f6d4d74557dd93903e5d"
BASE_AUDIT = PATHS.delivery / "data/audits/etf_volume_watch_750k/20261127"
COHORT = ROOT / "config/etf_volume_750k_lots_20261120.csv"
STATE = PATHS.state
CALENDAR = ROOT / "config/market_calendars/XSHG.json"
SHANGHAI = ZoneInfo("Asia/Shanghai")
CORRECTION = re.compile(r"(?:更正|取消|撤销|终止).*(?:分红|收益分配|折算|拆分|合并)|"
                        r"(?:分红|收益分配|折算|拆分|合并).*(?:更正|取消|撤销|终止)")
SINA_PROBE_FIXED = ("510300", "588000", "159915", "159530")
SINA_PROBE_PRIORITY_SH = ("513330",)
SINA_PROBE_PRIORITY_SZ = ("159941",)
SINA_PROBE_SIZE = 6
SINA_HEADER_FIELDS = ("etag", "age", "last-modified", "retry-after", "cache-control", "date")


def cohort_codes():
    cohort = pd.read_csv(COHORT, dtype={"fund_code": str})
    if cohort.empty or cohort["fund_code"].duplicated().any():
        raise ValueError("the frozen 750k cohort must be non-empty and unique")
    return set(cohort["fund_code"])


class TemporarySource(ValueError):
    """Provider transport failed for a verified request and can be retried."""


def temporary_capture(record):
    return (record.get("http_status") in {429, 500, 502, 503, 504}
            or record.get("error_type") in {"Timeout", "ReadTimeout", "ConnectTimeout",
                                           "ConnectionError"})


class RequestBudget:
    def __init__(self, session, maximum, offline):
        self.session = session
        self.maximum = maximum
        self.offline = offline
        self.used = 0

    def progress(self, stage, **fields):
        if hasattr(self, "attempt"):
            stamp = delivery.timestamp()
            if self.attempt.get("stage") != stage:
                self.attempt.setdefault("stages", []).append({"stage": stage, "at": stamp,
                                                            "elapsed": monotonic() - self.started})
            self.attempt.update(stage=stage, heartbeat_at=stamp, **fields)
            atomic_json(self.progress_path, self.attempt)

    def request(self, method, url, **kwargs):
        if self.offline:
            raise RuntimeError(f"offline capture missing: {url}")
        if self.maximum is not None and self.used >= self.maximum:
            raise RuntimeError("request budget exhausted")
        self.used += 1
        if hasattr(self, "attempt"):
            self.progress(self.attempt["stage"], requests=self.used)
        return self.session.request(method, url, **kwargs)

    def get(self, url, **kwargs):
        return self.request("GET", url, **kwargs)


@contextmanager
def lock_state(state):
    state.mkdir(parents=True, exist_ok=True)
    with lock_file(state / "run.lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def session_plan(calendar, target, previous, clock):
    today = clock.astimezone(SHANGHAI).date()
    target = target or today
    if not calendar.start <= target <= min(calendar.end, today):
        raise ValueError("target outside calendar or in the future")
    if target not in calendar.days:
        return target, [], "NON_TRADING_DAY"
    if clock < datetime.fromisoformat(calendar.closes[target.isoformat()]):
        return target, [], "MARKET_NOT_CLOSED"
    if target < BASE_DATE:
        raise ValueError("target precedes the trusted bootstrap date")
    return target, [day for day in calendar.days if previous < day <= target], "READY"


def read_optional(path, default):
    return store.read_json(path) if path.is_file() else default


def checkpoint_request(out, context):
    path = out / "request.json"
    if path.exists() and store.read_json(path) != context:
        raise ValueError("capture context changed; choose the original request window")
    if not path.exists():
        atomic_json(path, context)


def capture_prices(out, symbols, start, target, transport, interval):
    ledger = read_optional(out / "prices/transport.json", {})
    prices = {}
    volumes = {}
    missing = []
    for symbol in symbols:
        try:
            fields, entry = store.fetch_tencent(out, transport, ledger, symbol, "raw",
                                                start, target, interval)
        except ValueError as exc:
            history = ledger.get(f"{symbol}.raw", [])
            if history and temporary_capture(history[-1]):
                raise TemporarySource(f"{symbol}: Tencent temporarily unavailable") from exc
            raise
        checked_archive(out, entry["response"], entry["sha256"])
        if not store.price_attempt_ok(entry) or "day" not in fields:
            raise ValueError(f"{symbol}: Tencent raw day field unavailable")
        prices[symbol] = store.rows_to_closes(fields["day"], start, target)
        if target not in prices[symbol]:
            missing.append(symbol)
            if not transport.offline:
                entry["status"] = "TARGET_NOT_READY"
                atomic_json(out / "prices/transport.json", ledger)
        volumes[symbol] = {bar[0] for bar in fields["day"]
                           if start <= bar[0] <= target and Decimal(str(bar[5])) > 0}
    if missing:
        raise SourceNotReady(f"Tencent missing target-day closes: {missing}")
    return prices, volumes, fingerprint(out / "prices/transport.json")


def capture_official(out, records, base_indexes, start, target, transport, interval):
    path = out / "actions/transport.json"
    ledger = read_optional(path, {})
    indexes = {}
    for record in records:
        symbol, code = record["provider_symbol"], record["code"]
        if record["exchange"] == "SZSE":
            org = base_indexes[symbol]["identity"]["org_id"]
            args = (out, transport, ledger, code, org, start, target, interval)
            operation = store.cninfo_index
        else:
            args = (out, transport, ledger, code, start, target, interval)
            operation = store.sse_index
        notices, pages, reason = operation(*args)
        if reason and pages and temporary_capture(pages[-1]["record"]):
            raise TemporarySource(f"{symbol}: official index temporarily unavailable")
        if reason or any(not start <= notice["date"] <= target for notice in notices):
            raise ValueError(f"{symbol}: official index incomplete: {reason}")
        archive = DisclosureArchive(out, ledger)
        replayed, _, reason = operation(*args, fetch=archive.fetch)
        if reason or replayed != notices:
            raise ValueError(f"{symbol}: archived official index differs from live result")
        indexes[symbol] = {"announcements": notices, "pages": [{
            "request": page["request"], "sha256": page["record"]["sha256"],
            "response": page["record"]["response"],
        } for page in pages]}
    return indexes, ledger


def capture_documents(out, indexes, known, ledger, transport, interval):
    captures = {}
    for symbol, index in indexes.items():
        for notice in index["announcements"]:
            url, title = notice["url"], notice["title"]
            if url in known[symbol]:
                if known[symbol][url] != notice:
                    raise ValueError(f"{symbol}: official index revised notice {url}")
                continue
            action = (store.is_action_candidate(title, notice["source_kind"])
                      or bool(CORRECTION.search(title)))
            suspension = bool(re.search(r"停牌|复牌", title))
            if not action and not suspension:
                continue
            key = f"doc.{symbol}.{sha256(url.encode()).hexdigest()}"
            entry = store.fetch_http(out, transport, ledger, key, "GET", url,
                                     headers=store.HEADERS, interval=interval, suffix=".pdf")
            if temporary_capture(entry):
                raise TemporarySource(f"{symbol}: official document temporarily unavailable: {url}")
            if entry.get("http_status") != 200 or entry["status"] != "OK":
                raise ValueError(f"{symbol}: official document unavailable: {url}")
            path = checked_archive(out, entry["response"], entry["sha256"])
            captures[(symbol, url)] = (path, notice, action, suspension, entry)
    documents = [value[0] for value in captures.values()]
    for (symbol, url), entry, text in zip(captures, captures.values(),
                                         store.replay_pdf_text(documents), strict=True):
        _, notice, action, suspension, capture = entry
        if not text:
            raise ValueError(f"{symbol}: official PDF text unavailable: {url}")
        yield symbol, notice, action, suspension, capture, text


def merge_raw(symbol, previous, observed, overlap, expected):
    revised = [day for day in overlap
               if previous.get(day) != observed.get(day)]
    if revised:
        raise ValueError(f"{symbol}: historical raw price revision: {','.join(revised)}")
    extra = set(observed) - set(overlap) - set(expected)
    if extra:
        raise ValueError(f"{symbol}: Tencent returned non-session rows: {sorted(extra)}")
    return {**previous, **observed}


def merge_event(events, fact):
    key = tuple(fact[name] for name in ("symbol", "kind", "effective_date"))
    matches = [event for event in events
               if tuple(event[name] for name in ("symbol", "kind", "effective_date")) == key]
    if not matches:
        events.append(fact)
        return "CONFIRMED_EVENT"
    old = matches[0]
    terms = ("cash_per_share", "new_to_old_ratio")
    if any((Decimal(old[name]) if old.get(name) else None)
           != (Decimal(fact[name]) if fact.get(name) else None) for name in terms):
        raise ValueError(f"official event revision or conflicting terms: {key}")
    return "DUPLICATE"


def digest_entries(directory):
    files = {}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"release contains an unexpected symbolic link: {path}")
        if path.is_file():
            files[path.relative_to(directory).as_posix()] = fingerprint(path)
    return files


def release_path(state):
    pointer = state / "latest"
    if not pointer.is_symlink():
        if pointer.exists():
            raise ValueError("watchlist latest must be a symbolic link")
        return None
    path = pointer.resolve()
    if path.parent != (state / "versions").resolve():
        raise ValueError("watchlist latest escapes versions directory")
    return path


def validate_release(path):
    if PATHS.runtime:
        physical(path)
    receipt = store.read_json(path / "release.json")
    files = digest_entries(path)
    del files["release.json"]
    required = {"asset/manifest.json", "state.json", "metrics.csv", "hpr.json",
                "etf_volume_watch.html", "price_basis_audit.json", "sina_daily.parquet"}
    if receipt.get("version") == "1.1":
        required.add("hpr_7d.json")
    if (receipt["status"] != "ACCEPTED" or not required.issubset(files)
            or receipt.get("version") not in {"1.0", "1.1"}
            or files != receipt["files"]):
        raise ValueError(f"release artifact inventory or digest mismatch: {path.name}")
    target = date.fromisoformat(receipt["trade_date"])
    _, series = read_watchlist_adjusted_batch(path / "asset/manifest.json", target)
    expected_symbols = cohort_codes()
    if set(series) != expected_symbols:
        raise ValueError("release does not contain the frozen 750k cohort")
    return receipt


def _manifest_without_implementation_digest(manifest):
    value = json.loads(json.dumps(manifest))
    engine = value.get("adjustment_engine") or {}
    digest = engine.pop("implementation_sha256", None)
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("adjustment engine implementation digest missing")
    return value


def verify_source_captures(state, path, receipt):
    if receipt["source_version"] is None:
        return
    captures = (state / receipt["captures"]).resolve()
    if not captures.is_relative_to((state / "captures").resolve()):
        raise ValueError("release source capture path escapes state")
    coverage = store.read_json(path / "asset/coverage.json")
    for relative, key in (("prices/transport.json", "price_transport_sha256"),
                          ("actions/transport.json", "official_transport_sha256")):
        ledger = store.read_json(checked_archive(captures, relative, coverage[key]))
        for attempts in ledger.values():
            for attempt in attempts:
                if "response" in attempt:
                    checked_archive(captures, attempt["response"], attempt["sha256"])
    checked_archive(captures, "request.json", coverage["request_sha256"])
    if coverage.get("session_calendar_sha256"):
        checked_archive(captures, "session_calendar.json", coverage["session_calendar_sha256"])
    if coverage.get("reviewed_events_sha256"):
        checked_archive(captures, "reviewed_events.json", coverage["reviewed_events_sha256"])
    spot = state / "captures" / str(receipt["trade_date"]).replace("-", "") / (
        coverage["from_trade_date"].replace("-", "")
    ) / "sina"
    if "spot_capture" in coverage:
        spot = (state / coverage["spot_capture"]).resolve()
        if not spot.is_relative_to((state / "captures").resolve()):
            raise ValueError("spot capture escapes state")
    for code, digest in coverage["spot_receipt_sha256"].items():
        entry = store.read_json(checked_archive(spot, f"{code}.json", digest))
        checked_archive(spot, f"{code}.parquet", entry["sha256"])
        if original := entry.get("raw_response"):
            checked_archive(spot, original["file"], original["sha256"])


def point_latest(state, path):
    PATHS.check_writer(state)
    if path.parent != state / "versions":
        raise ValueError("unsafe version destination")
    physical(path)
    receipt = validate_release(path)
    if receipt.get("source_version") is not None:
        verify_source_captures(state, path, receipt)
    temporary = state / f".latest.{uuid4().hex}"
    try:
        temporary.symlink_to(Path("versions") / path.name, target_is_directory=True)
        os.replace(temporary, state / "latest")
    finally:
        temporary.unlink(missing_ok=True)


def resolve_correction(events, symbol, notice, evidence, text, sessions, decision):
    """Apply an evidence-pinned, explicitly reviewed correction or withdrawal."""
    if not decision or decision.get("replacement_sha256") != evidence["sha256"]:
        raise ValueError(f"{symbol}: unresolved action correction: {notice['url']}")
    previous = [event for event in events if event["symbol"] == symbol
                and event["url"] == decision.get("supersedes_url")
                and event["kind"] == decision.get("kind")
                and event["sha256"] == decision.get("supersedes_sha256")]
    if len(previous) != 1 or not decision.get("review_note"):
        raise ValueError(f"{symbol}: correction does not uniquely identify an approved event")
    old = previous[0]
    mode = decision.get("operation")
    if mode == "REPLACE":
        replacement, reason = store.fact_from_candidate_without_prices(
            symbol, {**notice, **evidence}, text, sessions)
        if reason or replacement["kind"] != old["kind"] or old.get("joint_order"):
            raise ValueError(f"{symbol}: correction terms or joint action order remain unresolved")
        events.remove(old)
        state = merge_event(events, {**evidence, **replacement})
        if state != "CONFIRMED_EVENT":
            raise ValueError(f"{symbol}: correction collides with another event")
    elif mode == "WITHDRAW":
        compact = re.sub(r"\s+", "", text)
        day = date.fromisoformat(old["effective_date"])
        previous_day = f"{day.year}年{day.month}月{day.day}日"
        if (not re.search(r"取消|撤销|终止", compact) or previous_day not in compact
                or old.get("joint_order")):
            raise ValueError(f"{symbol}: withdrawal scope remains unresolved")
        events.remove(old)
    else:
        raise ValueError(f"{symbol}: unsupported reviewed correction operation")
    return {**evidence, "status": f"REVIEWED_{mode}", "prior_event": old,
            "review_note": decision["review_note"]}


def collect_facts(out, indexes, history, ledger, transport, interval, sessions,
                  raw, volumes, target, resolutions=None):
    resolutions = resolutions or {}
    revisions = list(history.get("revisions", []))
    events = list(history["events"])
    suspensions = {symbol: dict(items) for symbol, items in history["suspensions"].items()}
    archive = dict(history["notices"])
    known = {symbol: {item["url"]: item for item in archive.get(symbol, [])}
             for symbol in indexes}
    dispositions = []
    pending_suspensions = []
    for symbol, notice, action, suspension, capture, text in capture_documents(
        out, indexes, known, ledger, transport, interval
    ):
        evidence = {"symbol": symbol, "announcement_date": notice["date"],
                    "url": notice["url"], "document": capture["response"],
                    "sha256": capture["sha256"],
                    "text_sha256": sha256(text.encode()).hexdigest(),
                    "fetched_at": capture["started_at"]}
        if action:
            if CORRECTION.search(notice["title"]):
                revision = resolve_correction(events, symbol, notice, evidence, text, sessions,
                                              resolutions.get(notice["url"]))
                dispositions.append(revision)
                revisions.append(revision)
                continue
            fact, reason = store.fact_from_candidate_without_prices(
                symbol, {**notice, **evidence}, text, sessions)
            if reason and not store.matches_joint_notice(text, symbol, events):
                raise ValueError(f"{symbol}: {reason}: {notice['url']}")
            status = "DUPLICATE" if reason else merge_event(events, {**evidence, **fact})
            dispositions.append({**evidence, "status": status})
        if suspension:
            pending_suspensions.append((symbol, evidence, text))

    for symbol, evidence, text in pending_suspensions:
        code = symbol.split(".")[0]
        fact = suspension_fact(text, code)
        corroboration = None
        if fact is None:
            for prior_symbol, prior_evidence, prior_text in pending_suspensions:
                if prior_symbol == symbol and prior_evidence["url"] != evidence["url"]:
                    fact = suspension_fact(text, code, corroborating_text=prior_text)
                    if fact is not None:
                        corroboration = prior_evidence
                        break
        status = suspension_status(fact, volumes[symbol])
        if fact is not None:
            day = fact["suspension_date"]
            if day <= target:
                if day in raw[symbol]:
                    raise ValueError(f"{symbol}: conflicting official suspension and bar: {day}")
                suspensions.setdefault(symbol, {})[day] = {
                    **evidence, **fact, "status": status, "corroboration": corroboration,
                }
            if status == "OFFICIAL_SUSPENSION_VOLUME_CONFLICT":
                raise ValueError(f"{symbol}: {status}: {day}")
        dispositions.append({**evidence, "status": status})
    for symbol, index in indexes.items():
        known[symbol].update({notice["url"]: notice for notice in index["announcements"]})
        archive[symbol] = list(known[symbol].values())
    return {"events": events, "suspensions": suspensions, "notices": archive,
            "revisions": revisions}, dispositions


def build_asset(path, previous, raw, history, sessions, target, coverage, *, generated_at=None):
    path.mkdir()
    (path / "prices").mkdir()
    events_path, coverage_path = path / "events.json", path / "coverage.json"
    atomic_json(events_path, {"events": history["events"]})
    atomic_json(coverage_path, coverage)
    calendar_days = [day for day in sessions if day <= target]
    write_csv(path / "sessions.csv", [("trade_date",), *((day,) for day in calendar_days)])
    instruments = []
    for previous_item in previous["instruments"]:
        symbol = previous_item["provider_symbol"]
        prices = raw[symbol]
        source_start = previous_item["source_window_start"]
        expected = {day for day in calendar_days if day >= source_start}
        missing = sorted(expected - prices.keys())
        evidence = history["suspensions"].get(symbol, {})
        if target not in prices or set(missing) - evidence.keys() or prices.keys() - expected:
            raise ValueError(f"{symbol}: missing target, unexplained gap or non-session bars: {missing}")
        events = [event for event in history["events"]
                  if event["symbol"] == symbol and source_start < event["effective_date"] <= target]
        actions, joint, reasons = store.action_facts_for(symbol, events, calendar_days, prices)
        if reasons:
            raise ValueError(f"{symbol}: unresolved corporate action application: {reasons}")
        values = store.engine.adjust_affine(prices, actions, target, same_day_order=joint)
        unrounded = {day: store.engine.decimal_value(v[0]) for day, v in values.items()}
        quotes = {day: close.quantize(store.TICK, rounding=ROUND_HALF_UP)
                  for day, close in unrounded.items()}
        if quotes[target] != prices[target] or any(close <= 0 for close in quotes.values()):
            raise ValueError(f"{symbol}: invalid adjusted anchor or quote")
        relative = f"prices/{symbol}.adjusted.csv"
        write_csv(path / relative, [
            ("trade_date", "close", "adjusted_close_unrounded", "raw_close",
             "scale_exact", "offset_exact", "price_basis", "adjustment_method"),
            *((day, quotes[day], unrounded[day], prices[day], values[day][1], values[day][2],
               "adjusted_etf_close", "qfq") for day in sorted(quotes)),
        ])
        days = sorted(quotes)
        metrics = metric_snapshot(days, [quotes[day] for day in days], target)
        for window in (30, 50, 200, 250):
            if any(day not in quotes for day in calendar_days[-window:]):
                metrics[f"ma{window}"] = None
                metrics[f"deviation_ma{window}"] = None
        quality = ("ACCEPTED_OFFICIAL_SUSPENSION" if missing else
                   "LISTING_LIMITED" if metrics["ma200"] is None else "ACCEPTED")
        identity = {name: previous_item[name] for name in (
            "symbol", "provider_symbol", "exchange", "name", "series_mode", "currency",
            "source", "source_endpoint", "price_basis", "adjustment_method", "listing_date",
            "listing_date_verified", "source_window_start", "point_in_time_verified",
            "validation_scope",
        )}
        instruments.append({
            **identity, "target_date": target, "anchor_date": target, "source_window_end": target,
            "corporate_action_status": "CONFIRMED_ACTION" if events else "CONFIRMED_NO_ACTION",
            "corporate_action_history_complete": True, "raw_capture": {"field": "day"},
            "quality_status": quality, "prices_csv": relative, "prices_sha256": fingerprint(path / relative),
            "first_trade_date": days[0], "last_trade_date": days[-1], "trade_days": len(days),
            "metrics": metrics, "missing_trade_dates": missing,
            "suspension_evidence": [evidence[day] for day in missing],
            "applied_actions": [{"kind": action.kind, "effective_date": action.effective,
                                 "amount": str(action.amount)} for action in actions],
        })
    hashes = {"events_sha256": fingerprint(events_path), "coverage_sha256": fingerprint(coverage_path)}
    audit_path = path / "evidence_audit.json"
    atomic_json(audit_path, {"status": "CORPORATE_ACTION_EVIDENCE_VERIFIED",
                             "target": target, **hashes, **coverage})
    manifest = {
        "dataset": WATCHLIST_DATASET, "pipeline_version": WATCHLIST_PIPELINE_VERSION,
        "collection_version": WATCHLIST_COLLECTION_VERSION, "daily_version": "1.0",
        "as_of": target, "completed_through": target, "lookback_years": 2, "generated_at": generated_at or now(),
        "watchlist_manifest_sha256": previous["watchlist_manifest_sha256"],
        "corporate_action_store": hashes,
        "adjustment_engine": {"version": "0.1", "anchor_date": target,
                              "quote_tick": str(store.TICK), "rounding": "ROUND_HALF_UP",
                              "implementation_sha256": fingerprint(Path(store.engine.__file__))},
        "calendar": {"csv": "sessions.csv", "csv_sha256": fingerprint(path / "sessions.csv"),
                     "start": calendar_days[0], "end": target},
        "evidence_audit": {"file": audit_path.name, "sha256": fingerprint(audit_path)},
        "quality": {"status": "WATCHLIST_ACCEPTED_WITH_DECLARED_LIMITATIONS"},
        "instruments": instruments,
    }
    atomic_json(path / "manifest.json", manifest)


class SourceNotReady(ValueError):
    """The source did not provide an eligible target session."""


class CollectionNotReady(SourceNotReady):
    """All attempted sources failed; carries one classified diagnostic per source."""

    def __init__(self, message, diagnostics):
        super().__init__(message)
        self.diagnostics = diagnostics


class ProbeWait(SourceNotReady):
    """Cold-start probe saw no target-day row yet; the full source cycle was skipped."""

    def __init__(self, probe):
        super().__init__(probe["label"])
        self.probe = probe
        self.reason = "SINA_PROBE_WAIT"


class SinaOutcome:
    """One Sina HTTP request and its classified, archived response."""

    __slots__ = (
        "code", "reason", "message", "frame", "capture", "last_date",
        "http_status", "temporary", "retry_after",
    )

    def __init__(self, code, reason, *, message="", frame=None, capture=None,
                 last_date=None, http_status=None, temporary=False, retry_after=0):
        self.code = code
        self.reason = reason
        self.message = message
        self.frame = frame
        self.capture = capture
        self.last_date = last_date
        self.http_status = http_status
        self.temporary = temporary
        self.retry_after = retry_after


def sina_probe_panel(codes, streak=0):
    """Six-code cold-start panel: fixed samples plus one rotating code per market."""
    universe = sorted(set(codes))
    fixed = [code for code in SINA_PROBE_FIXED if code in universe]
    sh = [code for code in universe if code not in fixed and code.startswith(("5", "6"))]
    sz = [code for code in universe if code not in fixed and not code.startswith(("5", "6"))]
    for pool, priority in ((sh, SINA_PROBE_PRIORITY_SH), (sz, SINA_PROBE_PRIORITY_SZ)):
        head = [code for code in priority if code in pool]
        pool[:] = head + [code for code in pool if code not in head]
    panel = list(fixed)
    if sh:
        panel.append(sh[streak % len(sh)])
    if sz:
        panel.append(sz[streak % len(sz)])
    for code in universe:
        if len(panel) >= min(SINA_PROBE_SIZE, len(universe)):
            break
        if code not in panel:
            panel.append(code)
    return panel[:max(SINA_PROBE_SIZE, len(fixed))]


def _sina_headers(response):
    headers = getattr(response, "headers", None) or {}
    lowered = {str(name).lower(): value for name, value in headers.items()}
    return {name: str(lowered[name]) for name in SINA_HEADER_FIELDS if name in lowered}


def _retry_after(response):
    value = _sina_headers(response).get("retry-after", "").strip()
    try:
        return max(0, int(value))
    except ValueError:
        return 0


def decode_sina_rows(code, symbol, payload):
    """Decode one captured payload with the same installed decoder as production."""
    from akshare.fund.fund_etf_sina import hk_js_decode, py_mini_racer

    decoder = py_mini_racer.MiniRacer()
    decoder.eval(hk_js_decode)
    rows = pd.DataFrame(decoder.call("d", payload))
    if rows.empty:
        return rows
    if "date" not in rows.columns or "close" not in rows.columns:
        raise ValueError("Sina K-line rows missing date or close")
    rows = rows.copy()
    rows["date"] = pd.to_datetime(rows["date"], errors="raise").dt.date
    return rows


def classify_sina_response(text, code, symbol, target, decode_rows=None):
    """Return (reason, frame, last_date, message) for one Sina K-line body."""
    envelope = re.match(r'\s*(?:var\s+)?KLC_K(?:L|2)_([a-z0-9]+)\s*=\s*"([^"]*)"', text)
    if envelope is None or envelope[1] != symbol:
        return "ENVELOPE_MISMATCH", None, None, f"{code}: Sina response identity or schema mismatch"
    try:
        rows = (decode_rows or decode_sina_rows)(code, symbol, envelope[2])
    except Exception as exc:  # decoder or payload schema failure
        return f"DECODE_OR_SCHEMA_{type(exc).__name__}", None, None, str(exc)[:300]
    if rows is None or rows.empty:
        return "EMPTY_ROWS", None, None, f"{code}: Sina response has no rows"
    if "date" not in rows.columns or "close" not in rows.columns:
        return "SCHEMA_MISMATCH", None, None, f"{code}: Sina rows missing date or close"
    try:
        days = pd.to_datetime(rows["date"], errors="raise").dt.date
    except Exception as exc:
        return f"DECODE_OR_SCHEMA_{type(exc).__name__}", None, None, str(exc)[:300]
    if days.isna().any():
        return "INVALID_DATE", None, None, f"{code}: Sina rows contain an invalid date"
    last = max(days)
    target_day = date.fromisoformat(target)
    hits = rows.loc[days.eq(target_day)]
    if len(hits) > 1:
        return "DUPLICATE_TARGET", None, last.isoformat(), f"{code}: duplicate target-day Sina rows"
    if hits.empty:
        reason = "OLDER_THAN_TARGET" if last < target_day else "TARGET_GAP"
        return reason, None, last.isoformat(), f"{code}: Sina has no {target} row (last {last})"
    frame = hits.assign(fund_code=code, price_provider="sina",
                        price_endpoint="fund_etf_hist_sina", series_price_basis="unadjusted")
    try:
        frame = validate_spot(frame, code, target)
    except SourceNotReady as exc:
        return "SOURCE_NOT_READY", None, last.isoformat(), str(exc)
    except ValueError as exc:
        reason = "INVALID_CLOSE" if "close" in str(exc).lower() else "INVALID_ROW"
        return reason, None, last.isoformat(), str(exc)
    return "TARGET_PRESENT", frame, last.isoformat(), ""


def request_sina_once(out, code, target, transport, decode_rows=None):
    """Make exactly one Sina HTTP request, archive it and classify the result."""
    from src.etf_signal.data_source import sina_symbol

    symbol = sina_symbol(code)
    url = f"https://finance.sina.com.cn/realstock/company/{symbol}/hisdata_klc2/klc_kl.js"
    try:
        response = transport.get(url, timeout=(5, 20), headers=store.HEADERS)
    except requests.Timeout as exc:
        return SinaOutcome(code, "NETWORK_TIMEOUT", message=type(exc).__name__, temporary=True)
    except requests.ConnectionError as exc:
        return SinaOutcome(code, "NETWORK_CONNECTION", message=type(exc).__name__, temporary=True)
    except requests.RequestException as exc:
        return SinaOutcome(code, "NETWORK_ERROR", message=type(exc).__name__, temporary=True)

    fetched = now()
    digest = sha256(response.content).hexdigest()
    relative = f"raw/{code}-{digest}.js"
    raw = out / relative
    raw.parent.mkdir(parents=True, exist_ok=True)
    if not raw.exists():
        with raw.open("xb") as stream:
            stream.write(response.content)
    checked_archive(out, relative, digest)

    status = response.status_code
    frame = None
    last = None
    message = ""
    if status == 200:
        text = getattr(response, "text", None)
        if text is None:
            text = response.content.decode("utf-8", errors="replace")
        reason, frame, last, message = classify_sina_response(
            text, code, symbol, target, decode_rows=decode_rows,
        )
    else:
        reason = f"HTTP_{status}"
        message = f"{code}: Sina HTTP {status}"
    temporary = status == 429 or 500 <= status < 600
    retry_after = _retry_after(response) if temporary else 0
    capture = {
        "file": relative, "sha256": digest, "url": url, "fetched_at": fetched,
        "http_status": status, "provider_symbol": symbol,
        "outcome": reason, "last_decoded_date": last,
        "target_rows": 1 if frame is not None else 0,
        "response_bytes": len(response.content),
        "http_headers": _sina_headers(response),
        "retry_after_seconds": retry_after,
    }
    atomic_json(out / "raw" / f"{code}-{uuid4().hex}.json", capture)
    return SinaOutcome(code, reason, message=message, frame=frame, capture=capture,
                       last_date=last, http_status=status, temporary=temporary,
                       retry_after=retry_after)


def _raise_sina_outcome(outcome):
    if outcome.temporary:
        error = TemporarySource(f"{outcome.code}: temporary Sina {outcome.reason}")
    elif outcome.reason in {"OLDER_THAN_TARGET", "TARGET_GAP", "EMPTY_ROWS", "SOURCE_NOT_READY"}:
        error = SourceNotReady(f"{outcome.code}: {outcome.reason}")
    else:
        error = ValueError(outcome.message or f"{outcome.code}: {outcome.reason}")
    error.reason = outcome.reason
    error.last_date = outcome.last_date
    error.http_status = outcome.http_status
    raise error


def validate_spot(frame, code, target):
    required = {"fund_code", "date", "close", "price_provider", "price_endpoint", "series_price_basis"}
    if not required.issubset(frame.columns):
        raise ValueError(f"{code}: Sina capture missing source or identity fields")
    if len(frame) > 1:
        raise ValueError(f"{code}: duplicate target-day Sina rows")
    days = pd.to_datetime(frame["date"], errors="coerce").dt.date
    if len(frame) != 1 or not days.eq(date.fromisoformat(target)).all():
        raise SourceNotReady(f"{code}: Sina capture must contain one target-day row")
    row = frame.iloc[0]
    if (row["fund_code"], row["price_provider"], row["price_endpoint"], row["series_price_basis"]) != (
        code, "sina", "fund_etf_hist_sina", "unadjusted"
    ):
        raise ValueError(f"{code}: Sina identity, source or price basis mismatch")
    try:
        close = Decimal(str(row["close"]))
    except InvalidOperation as exc:
        raise ValueError(f"{code}: invalid Sina close") from exc
    if not close.is_finite() or close <= 0:
        raise ValueError(f"{code}: invalid Sina close")
    return frame


def fetch_sina(out, code, target, transport, interval):
    for attempt in range(2):
        outcome = request_sina_once(out, code, target, transport)
        if outcome.reason == "TARGET_PRESENT":
            return outcome.frame, outcome.capture
        if outcome.temporary and not attempt:
            time.sleep(max(1, interval, outcome.retry_after))
            continue
        _raise_sina_outcome(outcome)
    raise AssertionError("Sina retry loop exhausted")


def write_spot_checkpoint(out, code, frame, original, target):
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{code}.parquet"
    temporary = path.with_suffix(".tmp")
    frame.to_parquet(temporary, index=False)
    os.replace(temporary, path)
    atomic_json(out / f"{code}.json", {
        "code": code, "trade_date": target, "sha256": fingerprint(path),
        "source": "sina:fund_etf_hist_sina", "price_basis": "unadjusted",
        "validated_at": now(), "raw_response": original,
        "archive_scope": "RAW_RESPONSE" if original else "LEGACY_NORMALIZED",
    })


def has_ready_spot_checkpoint(out, codes, target):
    """A valid target-day checkpoint means resume by gap; do not probe again."""
    for code in codes:
        path, receipt = out / f"{code}.parquet", out / f"{code}.json"
        if not path.is_file() or not receipt.is_file():
            continue
        try:
            archived = store.read_json(receipt)
            if (archived.get("code"), archived.get("sha256"), archived.get("source"),
                    archived.get("trade_date")) != (
                    code, fingerprint(path), "sina:fund_etf_hist_sina", str(target)):
                continue
            validate_spot(pd.read_parquet(path), code, str(target))
            return True
        except Exception:  # an invalid checkpoint is not evidence of readiness
            continue
    return False


def _probe_wait_streak(out):
    streak = 0
    for path in sorted((out / "probe").glob("*.json")):
        try:
            if store.read_json(path).get("status") == "WAIT":
                streak += 1
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return streak


def probe_sina_ready(out, spot, codes, target, transport, interval, attempt_id):
    """Probe at most six samples; only a real target-day hit unlocks the full cycle."""
    out, attempt_id = Path(out), str(attempt_id)
    streak = _probe_wait_streak(out)
    panel = sina_probe_panel(codes, streak)
    results = []
    ready = 0
    requested = 0
    stopped = None
    retry_after_seconds = 0
    for index, code in enumerate(panel):
        outcome = request_sina_once(spot, code, target, transport)
        requested += 1
        entry = {"code": code, "reason": outcome.reason, "http_status": outcome.http_status,
                 "last_decoded_date": outcome.last_date, "temporary": outcome.temporary,
                 "message": outcome.message}
        if outcome.reason == "TARGET_PRESENT":
            write_spot_checkpoint(spot, code, outcome.frame, outcome.capture, target)
            ready += 1
            entry["checkpoint"] = True
        results.append(entry)
        if outcome.reason == "HTTP_429":
            stopped = outcome.reason
            retry_after_seconds = outcome.retry_after
            break
        if index < len(panel) - 1:
            time.sleep(max(0, interval))
    if stopped == "HTTP_429":
        status = "THROTTLED"
        label = f"新浪抽查 {ready}/{len(panel)} · 限流等待"
    else:
        status = "PROCEED" if ready else "WAIT"
        label = f"新浪抽查 {ready}/{len(panel)}" + ("" if ready else " · 等待")
    summary = {
        "contract": "sina_probe/v1", "target": target, "attempt_id": attempt_id,
        "observed_at": now(), "wait_streak": streak, "panel": panel,
        "sample_size": len(panel), "requested": requested, "ready": ready,
        "status": status,
        "stopped_reason": stopped, "results": results,
        "retry_after_seconds": retry_after_seconds,
        "label": label,
    }
    atomic_json(out / "probe" / f"{attempt_id}.json", summary)
    return summary


def collect_spot(out, codes, target, transport, interval):

    out.mkdir(parents=True, exist_ok=True)
    frames = []
    missing = []
    reasons = {}
    for code in codes:
        path = out / f"{code}.parquet"
        receipt = out / f"{code}.json"
        if receipt.exists() and not path.exists():
            raise ValueError(f"{code}: accepted Sina checkpoint data missing")
        frame = None
        original = None
        if path.exists():
            digest = fingerprint(path)
            if receipt.exists():
                archived = store.read_json(receipt)
                if (archived.get("code"), archived.get("sha256"), archived.get("source")) != (
                    code, digest, "sina:fund_etf_hist_sina"
                ):
                    raise ValueError(f"{code}: Sina capture manifest mismatch")
                original = archived.get("raw_response")
                if original:
                    checked_archive(out, original["file"], original["sha256"])
            try:
                if receipt.exists() and archived.get("trade_date") != target:
                    raise SourceNotReady(f"{code}: stale Sina checkpoint")
                frame = validate_spot(pd.read_parquet(path), code, target)
            except ValueError:
                # Preserve a legacy invalid cache for diagnosis, outside the trusted checkpoint.
                if transport.offline:
                    raise
                diagnostic = out / "rejected" / f"{code}-{digest[:16]}"
                diagnostic.mkdir(parents=True, exist_ok=True)
                os.replace(path, diagnostic / path.name)
                if receipt.exists():
                    os.replace(receipt, diagnostic / receipt.name)
        if frame is None:
            if transport.offline:
                raise SourceNotReady(f"{code}: offline Sina close unavailable")
            try:
                frame, original = fetch_sina(out, code, target, transport, interval)
            except SourceNotReady as exc:
                missing.append(code)
                reasons[code] = getattr(exc, "reason", "SINA_NOT_READY")
                time.sleep(max(0, interval))
                continue
            write_spot_checkpoint(out, code, frame, original, target)
            time.sleep(interval)
        if not receipt.exists():
            atomic_json(receipt, {"code": code, "trade_date": target, "sha256": fingerprint(path),
                                  "source": "sina:fund_etf_hist_sina",
                                  "price_basis": "unadjusted", "validated_at": now(),
                                  "raw_response": original,
                                  "archive_scope": "RAW_RESPONSE" if original else "LEGACY_NORMALIZED"})
        frames.append(frame)
    if missing:
        error = SourceNotReady(f"Sina missing target-day closes: {missing}")
        error.reason = "SINA_TARGET_MISSING"
        error.diagnostics = reasons
        raise error
    return pd.concat(frames, ignore_index=True)


def render_release(path, previous_path, target, bars, sessions):
    from scripts.exploration import etf_volume_watch as dashboard

    cohort = pd.read_csv(dashboard.COHORT, dtype={"fund_code": str})
    symbols = set(cohort["fund_code"])
    candidate = path / "asset/manifest.json"
    manifest, series = read_watchlist_adjusted_batch(candidate, target, symbols)
    if (len(series) != len(cohort) or len(manifest["instruments"]) != len(cohort)
            or {item["symbol"] for item in manifest["instruments"]} != set(cohort["fund_code"])):
        raise ValueError("dashboard cohort mismatch")
    result = dashboard.calculate_adjusted_metrics(cohort, bars, sessions, target, series)
    records, hpr = load_hpr(candidate, target, symbols, require_store=True)
    add_hpr_columns(result, records)
    trend_dates = [
        pd.Timestamp(day).date().isoformat()
        for day in sessions if pd.Timestamp(day).date() <= target
    ][-7:]
    hpr_trend = calculate_hpr_history(
        candidate, target, symbols, trend_dates, records,
    )
    hpr_history = {
        row["symbol"]: row["observations"] for row in hpr_trend["results"]
    }
    window_start = (pd.Timestamp(target) - pd.DateOffset(years=2)).date().isoformat()
    if any(item["window_start"] != window_start or item["window_end"] != str(target)
           for item in records.values()):
        raise ValueError("HPR two-year window did not roll with the target")
    if (set(records) != symbols
            or not result["赔率状态"].isin(HPR_CALCULABLE).all()
            or not result["赔率数据质量"].isin({"FULL", "PARTIAL", "GAPPED"}).all()):
        raise ValueError("HPR quality gate failed")
    result["HPR来源"] = f"观察池自主前复权行情 · HPR V{HPR_ENGINE_VERSION}"
    result["HPR价格口径"] = "adjusted_etf_close"
    result = result.sort_values(["偏离MA200", "代码"], ascending=[False, True])
    result.to_csv(path / "metrics.csv", index=False, encoding="utf-8-sig")
    old = pd.read_csv(previous_path / "metrics.csv", dtype={"代码": str})
    fields = ["现价", *(f"MA{window}" for window in dashboard.WINDOWS),
              *(f"偏离MA{window}" for window in dashboard.WINDOWS if window > 1), "2年赔率"]
    diff = old.set_index("代码")[fields].join(
        result.set_index("代码")[fields], how="outer", lsuffix="_previous", rsuffix="_current",
        validate="one_to_one",
    )
    for field in fields:
        diff[f"{field}_delta"] = diff[f"{field}_current"] - diff[f"{field}_previous"]
    diff.to_csv(path / "metrics_price_basis_diff.csv", encoding="utf-8-sig")
    atomic_json(path / "hpr.json", hpr)
    atomic_json(path / "hpr_7d.json", hpr_trend)
    atomic_json(path / "price_basis_audit.json", {
        "status": "PASS", "trade_date": str(target), "anchor_matches": len(result),
        "current_price_source": "sina:fund_etf_hist_sina",
        "asset_sha256": manifest["manifest_sha256"],
        "previous_metrics_sha256": fingerprint(previous_path / "metrics.csv"),
        "hpr_quality": result["赔率数据质量"].value_counts().to_dict(),
    })
    formats = {name: "{:.4f}".format for name in ("现价", *(f"MA{n}" for n in dashboard.WINDOWS))}
    formats["单日涨幅"] = "{:+.2%}".format
    formats.update({f"偏离MA{n}": "{:+.2%}".format for n in dashboard.WINDOWS})
    formats["2年赔率"] = "{:.2f}".format
    tabs, panels, details, audit = dashboard.render_faf(
        cohort, result, path, formats, hpr_history=hpr_history,
    )
    html = dashboard.render_dashboard_html(
        target, result, tabs, panels, details, audit_url="audit.html",
    )
    audit_html = dashboard.render_audit_html(
        target, result, manifest, audit,
        data_url=".", candidate_url="asset/manifest.json",
        dashboard_url="etf_volume_watch.html", hpr_output=hpr,
        hpr_trend_output=hpr_trend,
    )
    (path / "etf_volume_watch.html").write_text(html, encoding="utf-8")
    (path / "audit.html").write_text(audit_html, encoding="utf-8")
    bars.to_parquet(path / "sina_daily.parquet", index=False)


def finish_version(state, stage, target, parent, **metadata):
    receipt = {"version": "1.1", "status": "ACCEPTED", "trade_date": str(target),
               "source_version": parent, "generated_at": now(),
               "files": digest_entries(stage), **metadata}
    atomic_json(stage / "release.json", receipt)
    final = state / "versions" / f"{target:%Y%m%d}-{fingerprint(stage / 'release.json')[:16]}"
    validate_release(stage)
    if final.exists():
        if validate_release(final) != receipt:
            raise ValueError("release version already exists with different content")
    else:
        os.rename(stage, final)
    return final


def bootstrap(state, calendar):
    root = state / "versions"
    for path in sorted(root.glob(f"{BASE_DATE:%Y%m%d}-*")):
        receipt = validate_release(path)
        if receipt.get("bootstrap_sha256") == BASE_SHA256:
            return path
    checked_archive(BASE_MANIFEST.parent, BASE_MANIFEST.name, BASE_SHA256)
    manifest, series = read_watchlist_adjusted_batch(BASE_MANIFEST, BASE_DATE)
    frozen = load_watchlist(WATCHLIST_ARCHIVE)
    events, coverage, indexes, dispositions = verify_action_evidence(
        WATCHLIST_ARCHIVE, frozen, str(BASE_DATE))
    prices = store.read_json(WATCHLIST_ARCHIVE / "prices/transport.json")
    for row in frozen["records"]:
        symbol = row["provider_symbol"]
        raw, _ = store.read_tencent_capture(WATCHLIST_ARCHIVE, prices, symbol, "raw",
                                          frozen["window_start"], str(BASE_DATE))
        served = {str(bar["trade_date"]): bar["raw_close"] for bar in series[row["code"]]["prices"]}
        if raw != served:
            raise ValueError(f"{symbol}: bootstrap raw prices differ from approved asset")
    frozen_suspensions = load_suspension_evidence(
        WATCHLIST_ARCHIVE, indexes, prices, frozen["window_start"], str(BASE_DATE))
    history = {
        "events": events,
        "suspensions": {symbol: {item["suspension_date"]: item for item in facts}
                        for symbol, facts in frozen_suspensions.items()},
        "notices": {symbol: index["announcements"] for symbol, index in indexes.items()},
    }
    expected_symbols = cohort_codes()
    if (any(fact["conflict"] for facts in frozen_suspensions.values() for fact in facts)
            or len(coverage) != len(series) or set(series) != expected_symbols):
        raise ValueError("bootstrap identity or suspension evidence incomplete")
    stage = root / f".stage-{uuid4().hex}"
    stage.mkdir(parents=True)
    try:
        shutil.copytree(BASE_MANIFEST.parent, stage / "asset")
        atomic_json(stage / "state.json", history)
        render_release(stage, BASE_AUDIT, BASE_DATE,
                       pd.read_parquet(BASE_AUDIT / "sina_daily.parquet"),
                       [day for day in calendar.days if day <= BASE_DATE])
        return finish_version(state, stage, BASE_DATE, None, bootstrap_sha256=BASE_SHA256,
                              evidence_count=len(dispositions))
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def read_parent(path):
    receipt = validate_release(path)
    target = date.fromisoformat(receipt["trade_date"])
    manifest, series = read_watchlist_adjusted_batch(path / "asset/manifest.json", target)
    raw = {item["provider_symbol"]: {
        str(bar["trade_date"]): bar["raw_close"]
        for bar in series[item["symbol"]]["prices"]
    } for item in manifest["instruments"]}
    return target, manifest, raw, store.read_json(path / "state.json")


def safe_version(state, name):
    if not re.fullmatch(r"\d{8}-[a-f0-9]{16}", name):
        raise ValueError(f"invalid release version: {name}")
    path = state / "versions" / name
    if path.is_symlink() or not path.is_dir():
        raise ValueError(f"release version unavailable: {name}")
    return path


def current_date(path):
    return date.fromisoformat(validate_release(path)["trade_date"]) if path else BASE_DATE


def latest_completed(calendar, clock):
    today = clock.astimezone(SHANGHAI).date()
    if today > calendar.end or today < calendar.start:
        raise ValueError("calendar does not cover the current Shanghai date")
    return max(day for day in calendar.days
               if day <= today and datetime.fromisoformat(calendar.closes[str(day)]) <= clock)


def report_status(state, calendar, clock):
    latest = release_path(state)
    local_day = clock.astimezone(SHANGHAI).date()
    covered = calendar.start <= local_day <= calendar.end
    use_target = latest_completed(calendar, clock) if covered else None
    date_published = current_date(latest) if latest else None
    return {"data_trade_date": str(date_published) if date_published else None,
            "expected_trade_date": str(use_target) if use_target else None,
            "stale": not covered or not date_published or date_published < use_target,
            "calendar_covered": covered,
            "latest_version": latest.name if latest else None,
            "calendar_valid_through": str(calendar.end),
            "calendar_days_remaining": (calendar.end - clock.astimezone(SHANGHAI).date()).days,
            "calendar_expiry_alert": (calendar.end - clock.astimezone(SHANGHAI).date()).days <= 30}


def run_version(state, target, parent, calendar, args, transport, expected_replay=None):
    previous, manifest, prior_raw, history = read_parent(parent)
    recent = [day for day in calendar.days if day <= previous][-5:]
    review_from = args.review_from or recent[0]
    if review_from < date.fromisoformat(min(item["source_window_start"] for item in manifest["instruments"])):
        raise ValueError("revision window precedes the archived price window")
    if review_from > previous:
        raise ValueError("revision window must overlap the prior completed batch")
    overlap = [str(day) for day in calendar.days if review_from <= day <= previous]
    pending = [str(day) for day in calendar.days if previous < day <= target]
    if not pending and not args.review_from:
        raise ValueError("same-day revision requires an explicit review window")
    if len(overlap) + len(pending) > 640:
        raise ValueError("Tencent output limit exceeded; catch up with an intermediate target")
    notice_start = min(previous - timedelta(days=30), review_from)
    capture_root = state / "captures" / f"{target:%Y%m%d}" / f"{previous:%Y%m%d}"
    if target == previous:
        capture_root = capture_root / parent.name
    default_review = review_from == recent[0]
    out = capture_root if default_review else capture_root / f"from-{review_from:%Y%m%d}"
    context = {"target": str(target), "prices_from": str(review_from), "notices_from": str(notice_start),
               "calendar_sha256": calendar.digest, "bootstrap_sha256": BASE_SHA256}
    reuse = getattr(args, "reuse_capture", None)
    if reuse:
        out = state / reuse
    check_capture(state, out)
    if reuse:
        archived = store.read_json(out / "request.json")
        if (any(archived[key] != context[key] for key in ("target", "calendar_sha256", "bootstrap_sha256"))
                or archived["prices_from"] > context["prices_from"]
                or archived["notices_from"] > context["notices_from"]):
            raise ValueError("reused capture does not cover the requested windows")
        context = archived
        overlap = [str(day) for day in calendar.days if context["prices_from"] <= str(day) <= str(previous)]
        capture_root = out if (out / "sina").is_dir() else out.parent
    spot = state / args.spot_capture if getattr(args, "spot_capture", None) else capture_root / "sina"
    check_capture(state, spot)
    checkpoint_request(out, context)
    saved_calendar = out / "session_calendar.json"
    if not saved_calendar.exists():
        atomic_json(saved_calendar, store.read_json(CALENDAR))
    if SessionCalendar.load(saved_calendar).digest != calendar.digest:
        raise ValueError("capture calendar snapshot mismatch")
    records, base_indexes = base_evidence()
    symbols = [row["provider_symbol"] for row in records]
    codes = [row["code"] for row in records]
    if (transport is not None and not getattr(transport, "offline", True)
            and not expected_replay and not getattr(args, "reuse_capture", None)
            and not getattr(args, "spot_capture", None)
            and not has_ready_spot_checkpoint(spot, codes, str(target))):
        transport.progress("sina_probe")
        probe = probe_sina_ready(
            out, spot, codes, str(target), transport, args.interval,
            (getattr(transport, "attempt", None) or {}).get("id") or uuid4().hex,
        )
        transport.progress("sina_probe", probe=probe, requests=transport.used)
        if probe.get("status") != "PROCEED":
            raise ProbeWait(probe)
    failures = []
    diagnostics = []
    for source in ("sina", "tencent", "official"):
        transport.progress(source)
        try:
            if source == "sina":
                bars = collect_spot(spot, codes, str(target), transport, args.interval)
            elif source == "tencent":
                observed, volumes, price_digest = capture_prices(
                    out, symbols, context["prices_from"], str(target), transport, args.interval)
            else:
                indexes, ledger = capture_official(
                    out, records, base_indexes, context["notices_from"], str(target),
                    transport, args.interval)
        except (SourceNotReady, TemporarySource, requests.Timeout, requests.ConnectionError) as exc:
            failures.append(f"{source}: {exc}")
            diagnostics.append({
                "source": source,
                "failure_class": _failure_class(exc),
                "reason": getattr(exc, "reason", None) or source.upper() + "_NOT_READY",
                **({"details": exc.diagnostics} if getattr(exc, "diagnostics", None) else {}),
            })
    if failures:
        raise CollectionNotReady(" | ".join(failures), diagnostics)
    transport.progress("quality", data_ready_at=delivery.timestamp())
    review_path = getattr(args, "price_review", None)
    review = store.read_json(review_path) if review_path else None
    if expected_replay:
        review = store.read_json(expected_replay / "asset/coverage.json").get("price_review")
    delivery.check_revisions(state, parent, prior_raw, observed, overlap, price_digest,
                             review, bool(expected_replay))
    raw = {}
    for item in manifest["instruments"]:
        symbol = item["provider_symbol"]
        eligible = [day for day in overlap if day >= item["source_window_start"]]
        raw[symbol] = merge_raw(symbol, prior_raw[symbol], observed[symbol], eligible, pending)
    session_strings = [str(day) for day in calendar.days]
    resolution_path = out / "reviewed_events.json"
    requested = getattr(args, "event_resolutions", None)
    if requested:
        if resolution_path.exists() and store.read_json(resolution_path) != store.read_json(requested):
            raise ValueError("event resolution changed for this capture; retain the prior review")
        if not resolution_path.exists():
            atomic_json(resolution_path, store.read_json(requested))
    resolutions = read_optional(resolution_path, {})
    history, dispositions = collect_facts(
        out, indexes, history, ledger, transport, args.interval, session_strings,
        raw, volumes, str(target), resolutions,
    )
    new_event_urls = {item["url"] for item in dispositions if item["status"] == "CONFIRMED_EVENT"}
    coverage = {
        "from_trade_date": str(previous), "pending_sessions": pending,
        "revision_check_sessions": overlap, "price_transport_sha256": price_digest,
        "official_transport_sha256": fingerprint(out / "actions/transport.json"),
        "request_sha256": fingerprint(out / "request.json"),
        "session_calendar_sha256": fingerprint(saved_calendar),
        "reviewed_events_sha256": fingerprint(resolution_path) if resolution_path.exists() else None, "dispositions": dispositions,
        "official_indexes": indexes,
        "counts": {"raw_series": len(observed), "official_indexes": len(indexes),
                   "candidate_dispositions": len(dispositions), "sina_closes": len(bars)},
        "late_applicable_events": [
            event for event in history["events"]
            if event["url"] in new_event_urls and event["effective_date"] <= str(previous)
        ],
        "spot_capture": spot.relative_to(state).as_posix(),
        "spot_receipt_sha256": {
            row["code"]: fingerprint(spot / f"{row['code']}.json")
            for row in records
        },
    }
    if target == previous:
        coverage["supersedes"] = parent.name
    if review:
        coverage["price_review"] = review
    stage = state / "versions" / f".stage-{uuid4().hex}"
    stage.mkdir(parents=True)
    try:
        # The rolling HPR evidence includes the exact input manifest digest.
        original = delivery.read(expected_replay / "asset/manifest.json") if expected_replay else {}
        build_asset(stage / "asset", manifest, raw, history, session_strings, str(target), coverage,
                    generated_at=original.get("generated_at"))
        atomic_json(stage / "state.json", history)
        transport.progress("build")
        render_release(stage, parent, target, bars, calendar.days)
        if expected_replay:
            verified = validate_release(expected_replay)
            hashes = digest_entries(stage)
            for name, sha in verified["files"].items():
                if not (name.startswith("asset/prices/") or name in {
                    "metrics.csv", "hpr.json", "hpr_7d.json",
                }):
                    continue
                if hashes.get(name) == sha:
                    continue
                # Engine relocation changes the provenance implementation digest
                # and therefore the manifest/HPR binding digest. Business outputs
                # must still match exactly and the manifest may differ only there.
                if name != "hpr_7d.json":
                    raise ValueError(f"offline replay differs: {name}")
                staged_hpr = store.read_json(stage / name)
                expected_hpr = store.read_json(expected_replay / name)
                staged_manifest_sha = hashes.get("asset/manifest.json")
                expected_manifest_sha = verified["files"].get("asset/manifest.json")
                if (staged_hpr.pop("adjusted_manifest_sha256", None) != staged_manifest_sha
                        or expected_hpr.pop("adjusted_manifest_sha256", None) != expected_manifest_sha
                        or staged_hpr != expected_hpr):
                    raise ValueError(f"offline replay differs: {name}")
                staged_manifest = _manifest_without_implementation_digest(
                    store.read_json(stage / "asset/manifest.json")
                )
                expected_manifest = _manifest_without_implementation_digest(
                    store.read_json(expected_replay / "asset/manifest.json")
                )
                if staged_manifest != expected_manifest:
                    raise ValueError("offline replay differs: asset/manifest.json")
        return finish_version(
            state, stage, target, parent.name, context=context,
            captures=out.relative_to(state).as_posix(),
            implementation_sha256=fingerprint(Path(__file__)),
        )
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def base_evidence():
    records = load_watchlist(WATCHLIST_ARCHIVE)["records"]
    base = store.read_json(checked_archive(BASE_MANIFEST.parent, BASE_MANIFEST.name, BASE_SHA256))
    audit = base["evidence_audit"]
    base_audit = store.read_json(checked_archive(BASE_MANIFEST.parent, audit["file"], audit["sha256"]))
    base_indexes = {}
    for row in records:
        symbol = row["provider_symbol"]
        index = checked_archive(WATCHLIST_ARCHIVE, f"actions/indexes/{symbol}.json",
                                base_audit["indexes"][symbol])
        base_indexes[symbol] = store.read_json(index)
    return records, base_indexes


def _failure_class(exc):
    if isinstance(exc, SourceNotReady):
        return "SOURCE_NOT_READY"
    if isinstance(exc, TemporarySource):
        return "TEMPORARY_SOURCE"
    if isinstance(exc, (requests.Timeout, requests.ConnectionError)):
        return "TRANSIENT_NETWORK"
    return "NON_RETRYABLE"


def checked_run_date(state, day):
    # A replay, promotion or rollback can change the receipt date after startup.
    physical(state / "runs" / str(day))
    return day


def execute(args, clock, state=STATE):
    calendar = SessionCalendar.load(CALENDAR)
    if args.status:
        result = report_status(state, calendar, clock)
        if result["calendar_covered"]:
            result.update(delivery.health(state, release_path(state), calendar, clock))
        return {"status": "STATUS", **result}
    if args.dry_run:
        previous = current_date(release_path(state))
        target, pending, status = session_plan(calendar, args.date, previous, clock)
        return {"status": status, "dry_run": True, "target": str(target),
                "pending_sessions": [str(day) for day in pending]}
    PATHS.check_writer(state)
    target = checked_run_date(state, args.date or clock.astimezone(SHANGHAI).date())
    with lock_state(state):
        PATHS.check_writer(state)
        started = monotonic()
        transport = RequestBudget(requests.Session(), args.max_requests, args.offline or args.replay)
        result = {}
        transport.started = started
        transport.progress_path = state / "progress.json"
        transport.attempt = {"id": uuid4().hex, "started_at": clock.isoformat()}
        transport.progress("start", target=str(target), scheduled=getattr(args, "scheduled", False),
                           manual=getattr(args, "manual", False))
        switched = False

        def publish(path):
            nonlocal switched
            if getattr(args, "scheduled", False) and not getattr(args, "manual", False):
                if delivery.active_date(calendar, datetime.now(SHANGHAI)) != target:
                    raise ValueError("scheduled target superseded")
                if delivery.read(state / "rollback.json"):
                    raise ValueError("rollback hold")
            elif getattr(args, "scheduled", False) and delivery.read(state / "rollback.json"):
                raise ValueError("rollback hold")
            if not args.rollback:
                approved = delivery.read(path / "asset/coverage.json").get("price_review") or {}
                for issue in delivery.open_reviews(state):
                    if issue["id"] != approved.get("id") or not args.publish_version:
                        raise ValueError(f"pending price review: {issue['id']}")
            transport.progress("publish", intended_version=path.name)
            point_latest(state, path)
            switched = True
            transport.progress("published", validated_at=delivery.timestamp())

        try:
            latest = release_path(state)
            if getattr(args, "scheduled", False) and delivery.read(state / "rollback.json"):
                result = {"status": "ROLLBACK_HOLD"}
                return result
            if args.rollback:
                if latest is None:
                    raise ValueError("no published release to roll back")
                previous = validate_release(latest)["source_version"]
                if previous is None:
                    raise ValueError("bootstrap release has no predecessor")
                target = checked_run_date(state, current_date(safe_version(state, previous)))
                atomic_json(state / "rollback.json", {"version": previous, "at": delivery.timestamp()})
                publish(safe_version(state, previous))
                result = {"status": "ROLLED_BACK", "version": previous}
                return result
            if args.publish_version:
                release = safe_version(state, args.publish_version)
                receipt = validate_release(release)
                target = checked_run_date(state, date.fromisoformat(receipt["trade_date"]))
                if args.date and args.date != target:
                    raise ValueError("publish target does not match release date")
                if latest and release == latest:
                    result = {"status": "ALREADY_PUBLISHED", "version": latest.name}
                    return result
                parent = latest or bootstrap(state, calendar)
                if receipt["source_version"] != parent.name and release != parent:
                    raise ValueError("shadow release does not extend current publication")
                publish(release)
                result = {"status": "PUBLISHED", "version": release.name}
                return result
            replay = safe_version(state, args.replay) if args.replay else None
            if replay:
                receipt = validate_release(replay)
                target = checked_run_date(state, date.fromisoformat(receipt["trade_date"]))
                if args.date and args.date != target:
                    raise ValueError("replay target does not match release date")
                if receipt["source_version"] is None:
                    raise ValueError("bootstrap uses the original frozen archive replay command")
                args.review_from = date.fromisoformat(receipt["context"]["prices_from"])
                args.reuse_capture = receipt["captures"]
                args.spot_capture = store.read_json(replay / "asset/coverage.json").get("spot_capture")
                saved_calendar = state / receipt["captures"] / "session_calendar.json"
                if saved_calendar.is_file():
                    pinned = SessionCalendar.load(saved_calendar)
                    if pinned.digest != receipt["context"]["calendar_sha256"]:
                        raise ValueError("replay calendar differs from the accepted capture")
                    calendar = pinned
                latest = safe_version(state, receipt["source_version"])
            previous = current_date(latest)
            target, pending, status = session_plan(calendar, target, previous, clock)
            if status != "READY":
                result = {"status": status}
                return result
            if target < previous:
                raise ValueError("historical target requires --replay against its archived release")
            revising = bool(target == previous and latest and args.review_from)
            if revising and args.publish:
                raise ValueError("review same-day differences before --publish-version")
            if target == previous and latest and not revising:
                result = {"status": "ALREADY_PUBLISHED", "version": latest.name}
                return result
            parent = latest or bootstrap(state, calendar)
            if not pending and not revising:
                path = parent
            else:
                version = None
                overrides = ("price_review", "review_from", "reuse_capture", "event_resolutions", "spot_capture")
                if not replay and not any(getattr(args, key, None) for key in overrides):
                    for candidate in sorted((state / "versions").glob(f"{target:%Y%m%d}-*")):
                        receipt = validate_release(candidate)
                        if delivery.read(candidate / "asset/coverage.json").get("price_review"):
                            continue
                        if receipt["source_version"] == parent.name:
                            version = candidate
                            break
                path = version or run_version(state, target, parent, calendar, args, transport, replay)
            if args.publish:
                publish(path)
            result = {"status": "PUBLISHED" if args.publish else "REPLAYED" if replay else "SHADOW_ACCEPTED",
                      "version": path.name, "pending_sessions": [str(day) for day in pending]}
            return result
        except Exception as exc:
            result = {"status": "FAILED", "error": f"{type(exc).__name__}: {exc}",
                      "failure_class": _failure_class(exc)}
            if getattr(exc, "reason", None):
                result["failure_reason"] = exc.reason
            if getattr(exc, "diagnostics", None):
                result["diagnostics"] = exc.diagnostics
            if isinstance(exc, ProbeWait):
                result["probe"] = exc.probe
                result["retry_after_seconds"] = exc.probe.get("retry_after_seconds", 0)
            return result
        finally:
            if (args.publish or args.publish_version or args.rollback) and result.get("status") in {
                "PUBLISHED", "ALREADY_PUBLISHED", "ROLLED_BACK"
            }:
                version = release_path(state)
                if (version / "release.json").is_file():
                    transport.progress("delivery", target=str(target))
                    try:
                        result.update(delivery.complete(state, version, switched))
                        if args.publish_version:
                            review = delivery.read(version / "asset/coverage.json").get("price_review")
                            for issue in delivery.open_reviews(state):
                                if review and review["id"] == issue["id"]:
                                    issue.update(status="CLOSED", resolution=review, version=version.name)
                                    atomic_json(state / "issues" / (issue["id"] + ".json"), issue)
                        if not args.rollback and not getattr(args, "scheduled", False):
                            (state / "rollback.json").unlink(missing_ok=True)
                    except Exception as exc:
                        result.update(report_status=result["status"], status="FAILED",
                                      failure_class="DELIVERY_VERIFY", error=str(exc))
            transport.session.close()
            transport.progress("finished", finished_at=delivery.timestamp(), outcome=result.get("status"), error=result.get("error"))
            result["attempt"] = transport.attempt
            result.update({**PATHS.identity, "target": str(target), "network_requests_budgeted": transport.used,
                           "elapsed_seconds": round(monotonic() - started, 3)})
            try:
                result.update(report_status(state, calendar, clock))
            except (OSError, ValueError, KeyError) as exc:
                result["publication_status_error"] = str(exc)
            if result.get("failure_class") == "NON_RETRYABLE":
                key = sha256(result["error"].encode()).hexdigest()
                issue = state / "issues" / f"{key}.json"
                if not issue.exists():
                    atomic_json(issue, {"id": key, "status": "OPEN", "first_seen": result})
            atomic_json(state / "last_run.json", result)
            physical(state / "runs" / str(target))
            atomic_json(state / "runs" / str(target) / (transport.attempt["id"] + ".json"), result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat)
    parser.add_argument("--price-review", type=Path)
    parser.add_argument("--review-from", type=date.fromisoformat,
                        help="include older archived raw sessions in revision detection")
    parser.add_argument("--event-resolutions", type=Path)
    parser.add_argument("--spot-capture", type=Path)
    parser.add_argument("--reuse-capture", type=Path, help="verified target capture under the local state")
    parser.add_argument("--interval", type=float, default=0.35)
    parser.add_argument("--max-requests", type=int, default=1500)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--rollback", action="store_true")
    mode.add_argument("--replay", metavar="VERSION")
    mode.add_argument("--publish", action="store_true")
    mode.add_argument("--publish-version", metavar="VERSION")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--scheduled", action="store_true")
    parser.add_argument("--manual", action="store_true",
                        help="explicitly authorized one-off retry outside scheduled windows")
    args = parser.parse_args()
    if args.interval < 0 or args.max_requests < 0:
        parser.error("interval and request budget must be nonnegative")
    try:
        result = execute(args, datetime.now(SHANGHAI))
    except (OSError, ValueError) as exc:
        result = {"status": "FAILED", "error": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(1 if result["status"] == "FAILED" else 0)


if __name__ == "__main__":
    main()
