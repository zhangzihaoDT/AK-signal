"""P3 pilot: bounded, resumable Longbridge SDK collection, never production publishing."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import InvalidOperation
import fcntl
import hashlib
import json
import math
from pathlib import Path
import time
from uuid import uuid4
from zoneinfo import ZoneInfo

from .etf_adjusted_build import (
    ENDPOINT, atomic_write, build, digest, read_segment,
)
from .calendar import SessionCalendar
from .etf_adjusted import read_adjusted_manifest
from .etf_adjusted_backfill import SCOPE, validate_backfill
from .etf_adjusted_plan import PLAN_VERSION, canonical, validate_plan, window_start
from .longbridge_source import quote_context

SHANGHAI = ZoneInfo("Asia/Shanghai")
SUCCESS = {"FULL", "PARTIAL_LISTING", "GAPPED"}
MONTHLY_QUOTA_CODE = 301607
MONTHLY_QUOTA_STOP = "MONTHLY_HISTORY_QUOTA_EXHAUSTED"


def write_json(path, data):
    atomic_write(path, lambda f: json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False))


def now():
    return datetime.now(timezone.utc)


def _enum(value):
    return str(getattr(value, "name", value)).split(".")[-1]


class SDKSource:
    """Archive SDK-returned fields, not wire bytes; use no quote/trade fallback."""
    def __init__(self, root):
        self.root = root
        self.ctx = None

    def _context(self):
        if self.ctx is None:
            env = self.root / ".env"
            self.ctx = quote_context(env if env.is_file() else None)
        return self.ctx

    def identity(self, symbol):
        return [{key: str(getattr(row, key, "") or "") for key in
                 ("symbol", "name_cn", "name_en", "exchange", "currency", "board")}
                for row in self._context().static_info([symbol])]

    def bars(self, symbol, start, end):
        from longbridge.openapi import AdjustType, Period, TradeSessions
        rows = self._context().history_candlesticks_by_date(
            symbol, Period.Day, AdjustType.ForwardAdjust, start, end, TradeSessions.Intraday)
        return [{
            "timestamp": row.timestamp.astimezone(SHANGHAI).isoformat(),
            "timestamp_conversion": ("sdk_host_local_to_market" if row.timestamp.tzinfo is None
                                     else "aware_to_market"),
            "trade_session": _enum(row.trade_session),
            **{key: str(getattr(row, key)) for key in
               ("open", "high", "low", "close", "volume", "turnover")},
        } for row in rows]


class RequestBudget:
    def __init__(self, max_requests, interval, failure_limit, sleep=time.sleep, clock=time.monotonic):
        if max_requests < 0 or not math.isfinite(interval) or interval < 0 or failure_limit < 1:
            raise ValueError("invalid request budget")
        self.limit, self.interval, self.failure_limit = max_requests, interval, failure_limit
        self.sleep, self.clock = sleep, clock
        self.count = self.errors = 0
        self.last = None
        self.stop_reason = None

    def blocked(self):
        if self.stop_reason:
            return self.stop_reason
        if self.errors >= self.failure_limit:
            return "CIRCUIT_OPEN"
        if self.count >= self.limit:
            return "REQUEST_BUDGET_EXHAUSTED"
        return None

    def take(self):
        reason = self.blocked()
        if reason:
            raise RuntimeError(reason)
        if self.last is not None:
            self.sleep(max(0, self.interval - (self.clock() - self.last)))
        self.last = self.clock()
        self.count += 1

    def record(self, ok):
        self.errors = 0 if ok else self.errors + 1


def _payload(batch, receipt):
    path = batch / receipt["response"]
    if not path.resolve().is_relative_to(batch.resolve()) or digest(path) != receipt["sha256"]:
        raise ValueError("cached response SHA-256 mismatch")
    archive = json.loads(path.read_text())
    if (archive["request"] != receipt["request"] or archive["saved_at"] != receipt["saved_at"]
            or archive.get("isError") or archive.get("source_adapter") != "longbridge_sdk"
            or len(archive["content"]) != 1):
        raise ValueError("cached response metadata mismatch")
    return json.loads(archive["content"][0]["text"])


def _identity(batch, receipt, symbol):
    rows = _payload(batch, receipt)
    exchange = {"SH": "SSE", "SZ": "SZSE"}[symbol.split(".")[1]]
    if (not isinstance(rows, list) or len(rows) != 1 or rows[0].get("symbol") != symbol
            or rows[0].get("exchange") != exchange or rows[0].get("currency") != "CNY"
            or not rows[0].get("name_cn")):
        raise ValueError("identity mismatch or empty static response")
    return rows[0]


def _bars(batch, receipt, symbol, calendar, listing, target):
    _payload(batch, receipt)
    start, end, rows = read_segment(batch, receipt, symbol, calendar, listing, target)
    if start != max(window_start(target), listing) or end != target:
        raise ValueError("cached request window mismatch")
    expected = {day for day in calendar.days if start <= day <= target}
    missing = sorted(expected - rows.keys())
    if target not in rows:
        return "TARGET_CLOSE_MISSING", len(rows), len(expected), missing
    quality = "GAPPED" if missing else ("PARTIAL_LISTING" if listing > window_start(target) else "FULL")
    return quality, len(rows), len(expected), missing


def _capture(batch, entry, phase, request, call, validate, budget, attempts, backoff, save, clock_now):
    """Record every attempt; successful archived responses are immutable files."""
    # Recover a response whose checksum was committed before an interruption.
    # STARTED without a recorded checksum is deliberately not trusted.
    for previous in reversed(entry["attempts"]):
        if previous["phase"] != phase or previous["request"] != request:
            continue
        if previous["status"] in {"ARCHIVED", "VALIDATED"}:
            receipt = {key: previous[key] for key in ("request", "response", "saved_at", "sha256")}
            value = validate(receipt)  # Fail closed if a recorded archive changed.
            previous["status"] = "VALIDATED"
            save()
            return (receipt, value, previous), None
        if previous["status"] == "STARTED":
            previous["status"] = "INTERRUPTED"
            save()
        break
    for attempt in range(attempts):
        blocked = budget.blocked()
        if blocked:
            return None, blocked
        if attempt:
            budget.sleep(backoff * 2 ** (attempt - 1))
        budget.take()
        name = f"raw/{entry['symbol']}.{phase}.{uuid4().hex}.json"
        attempt_record = {"phase": phase, "request": request, "response": name,
                          "started_at": clock_now().isoformat(), "status": "STARTED"}
        entry["attempts"].append(attempt_record)
        save()
        attempt_started = budget.clock()
        try:
            data = call()
        except Exception as exc:
            budget.record(False)
            attempt_record.update(status="REQUEST_FAILED", error_type=type(exc).__name__,
                                  finished_at=clock_now().isoformat(),
                                  elapsed_seconds=round(budget.clock() - attempt_started, 3))
            from longbridge.openapi import OpenApiException

            if isinstance(exc, OpenApiException):
                code = getattr(exc, "code", None)
                if type(code) is not int:
                    code = next((arg for arg in exc.args if type(arg) is int), None)
                if code is not None:
                    attempt_record["provider_code"] = code
                if code == MONTHLY_QUOTA_CODE:
                    budget.stop_reason = MONTHLY_QUOTA_STOP
            save()
            continue
        budget.record(True)
        saved_at = clock_now().isoformat()
        write_json(batch / name, {"source_adapter": "longbridge_sdk", "request": request,
                                 "saved_at": saved_at, "isError": False,
                                 "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False,
                                                                                 allow_nan=False)}]})
        receipt = {"request": request, "response": name, "saved_at": saved_at,
                   "sha256": digest(batch / name)}
        attempt_record.update(receipt, status="ARCHIVED", finished_at=saved_at,
                              elapsed_seconds=round(budget.clock() - attempt_started, 3))
        save()
        try:
            value = validate(receipt)
        except (ValueError, TypeError, KeyError, InvalidOperation, OSError) as exc:
            attempt_record.update(status="INVALID_RESPONSE", error_type=type(exc).__name__,
                                  failure_reason=str(exc))
            save()
            return None, "INVALID_RESPONSE"
        attempt_record["status"] = "VALIDATED"
        save()
        return (receipt, value, attempt_record), None
    return None, budget.blocked() or "RETRIES_EXHAUSTED"


def _reuse_candidates(batch, target, calendar_path, candidates):
    """Index same-target, hash-verified SDK receipts from explicit batches."""
    indexed = {}
    audit = []
    for candidate in map(Path, candidates):
        check = {"batch": str(candidate), "status": "REJECTED"}
        audit.append(check)
        try:
            manifest_path = candidate / "manifest.json"
            manifest = read_adjusted_manifest(manifest_path, target)
            manifest_hash = digest(manifest_path)
            report = json.loads((candidate / "collection_report.json").read_text())
            checkpoint = json.loads((candidate / "checkpoint.json").read_text())
            source_plan = json.loads((candidate / "plan.json").read_text())
            calendar_hash = digest(calendar_path)
            if (candidate.resolve() == batch.resolve()
                    or manifest.get("collection_version") != PLAN_VERSION
                    or report.get("candidate_manifest") != {"path": "manifest.json", "sha256": manifest_hash}
                    or checkpoint["signature"] != report["signature"]
                    or checkpoint["signature"]["plan_sha256"] != hashlib.sha256(canonical(source_plan)).hexdigest()
                    or checkpoint["signature"]["calendar_sha256"] != calendar_hash
                    or digest(candidate / "calendar.source.json") != calendar_hash):
                raise ValueError("candidate target, version, receipt or calendar mismatch")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            check["reason"] = str(exc)
            continue
        check.update(status="VERIFIED", manifest_sha256=manifest_hash, symbols=len(manifest["instruments"]))
        for spec in manifest["instruments"]:
            symbol = spec["provider_symbol"]
            entry = checkpoint["records"].get(symbol, {})
            indexed.setdefault(symbol, []).append((candidate, manifest_hash, spec, entry))
    return indexed, audit


def _reuse_entry(batch, indexed, item, calendar, target, identity_request, history_request):
    symbol = item["provider_symbol"]
    receipts = []
    rejected = []
    for candidate, manifest_hash, spec, entry in indexed.get(symbol, []):
        try:
            if (entry.get("status") not in {"FULL", "PARTIAL_LISTING"}
                    or spec.get("source_adapter") != "longbridge_sdk"
                    or spec.get("source_endpoint") != ENDPOINT
                    or spec.get("listing_date_verified") is not True
                    or spec.get("listing_date") != item["listing_date"]
                    or entry["identity"]["request"] != identity_request
                    or entry["bars"]["request"] != history_request
                    or spec.get("captures") != [entry["bars"]]):
                raise ValueError("identity, listing, quality or exact request differs")
            _identity(candidate, entry["identity"], symbol)
            result = _bars(candidate, entry["bars"], symbol, calendar,
                           date.fromisoformat(item["listing_date"]), target)
            if result[0] != entry["status"]:
                raise ValueError("archived coverage differs")
        except (OSError, ValueError, KeyError, TypeError, InvalidOperation) as exc:
            rejected.append({"batch": str(candidate), "reason": str(exc)})
            continue
        receipts.append((candidate, manifest_hash, spec, entry, result))
    if not receipts:
        return None, rejected
    if len({spec["prices_sha256"] for _, _, spec, _, _ in receipts}) != 1:
        return None, rejected + [{"reason": "candidate price versions disagree"}]
    candidate, manifest_hash, _, entry, (status, actual, expected, missing) = receipts[0]
    imported = {"symbol": symbol, "attempts": [], "status": status,
                "actual_sessions": actual, "expected_sessions": expected, "missing_dates": missing,
                "reused_from": {"batch": str(candidate), "manifest_sha256": manifest_hash}}
    for phase in ("identity", "bars"):
        receipt = entry[phase]
        payload = candidate.joinpath(receipt["response"]).read_bytes()
        if hashlib.sha256(payload).hexdigest() != receipt["sha256"]:
            raise ValueError("reuse source archive changed while importing")
        destination = batch / receipt["response"]
        if destination.parent != batch / "raw":
            raise ValueError("unsupported reuse archive location")
        atomic_write(destination, lambda stream: stream.write(payload.decode("utf-8")))
        imported[phase] = receipt
    return imported, rejected


def _run(batch, plan, calendar_path, source, *, max_requests, interval, attempts,
         backoff, failure_limit, sleep, monotonic, clock_now, allow_incomplete, reuse_batches):
    backfill = plan.get("scope") == SCOPE
    if backfill:
        target, instruments, blocked = validate_backfill(plan)
        missing_slots = {"listing_evidence": len(blocked)}
    else:
        target, instruments = validate_plan(plan)
        blocked = []
        missing_slots = plan["missing_slots"]
    complete = not any(missing_slots.values())
    if not complete and not allow_incomplete:
        raise ValueError("cohort evidence incomplete; explicit partial-pilot opt-in required")
    calendar = SessionCalendar.load(calendar_path)
    if (calendar.exchange != "XSHG" or target not in calendar.days
            or not calendar.start <= window_start(target) <= target <= calendar.end):
        raise ValueError("pilot calendar does not cover the two-year target window")
    current = clock_now()
    if current.tzinfo is None or current < datetime.fromisoformat(calendar.closes[target.isoformat()]):
        raise ValueError("target session is not complete")
    if not 1 <= attempts <= 5 or not math.isfinite(backoff) or backoff < 0:
        raise ValueError("invalid retry settings")
    signature = {"plan_sha256": hashlib.sha256(canonical(plan)).hexdigest(),
                 "calendar_sha256": digest(calendar_path), "collection_version": PLAN_VERSION}
    state_path = batch / "checkpoint.json"
    if state_path.exists():
        state = json.loads(state_path.read_text())
        if state["signature"] != signature:
            raise ValueError("resume plan/calendar changed; use a new run ID")
        if digest(batch / "calendar.source.json") != signature["calendar_sha256"]:
            raise ValueError("frozen calendar SHA-256 mismatch")
        if hashlib.sha256(canonical(json.loads((batch / "plan.json").read_text()))).hexdigest() != signature["plan_sha256"]:
            raise ValueError("frozen plan SHA-256 mismatch")
    else:
        if any(p.name != ".lock" for p in batch.iterdir()):
            raise ValueError("nonempty run without checkpoint; use a new run ID")
        (batch / "raw").mkdir()
        write_json(batch / "plan.json", plan)
        # Exact source bytes, not reserialized calendar.
        atomic_write(batch / "calendar.source.json",
                     lambda f: f.write(Path(calendar_path).read_bytes().decode("utf-8")))
        state = {"signature": signature, "records": {}, "runs": []}
    def save():
        write_json(state_path, state)
    save()
    budget = RequestBudget(max_requests, interval, failure_limit, sleep, monotonic)
    started = current.isoformat()
    indexed, reuse_audit = _reuse_candidates(batch, target, calendar_path, reuse_batches)
    for item in instruments:
        symbol = item["provider_symbol"]
        listing = date.fromisoformat(item["listing_date"])
        start = max(window_start(target), listing)
        entry = state["records"].setdefault(symbol, {"symbol": symbol, "attempts": []})
        identity_request = {"symbol": symbol, "endpoint": "static_info"}
        history_request = {"symbol": symbol, "period": "day", "forward_adjust": True,
                           "trade_sessions": "intraday", "start": start.isoformat(), "end": target.isoformat()}
        # Validate previously accepted receipts before reusing them. Corruption is
        # a hard failure, not a reason to silently fetch a replacement.
        if "identity" in entry:
            if entry["identity"]["request"] != identity_request:
                raise ValueError("cached identity request changed")
            _identity(batch, entry["identity"], symbol)
        if entry.get("status") in SUCCESS:
            if entry["bars"]["request"] != history_request:
                raise ValueError("cached history request changed")
            result = _bars(batch, entry["bars"], symbol, calendar, listing, target)
            if result[0] != entry["status"]:
                raise ValueError("cached history quality changed")
            continue
        if symbol in indexed and not entry["attempts"]:
            imported, rejected = _reuse_entry(batch, indexed, item, calendar, target,
                                              identity_request, history_request)
            if rejected:
                entry["reuse_rejections"] = rejected
            if imported is not None:
                entry.update(imported)
                save()
                continue
        if budget.blocked():
            entry["status"] = budget.blocked()
            continue
        if "identity" not in entry:
            captured, reason = _capture(
                batch, entry, "identity", identity_request, lambda: source.identity(symbol),
                lambda receipt: _identity(batch, receipt, symbol), budget, attempts, backoff, save, clock_now)
            if reason:
                entry["status"] = reason
                save()
                continue
            entry["identity"] = captured[0]
            captured[2]["status"] = "CONSUMED"
            save()
        captured, reason = _capture(
            batch, entry, "history", history_request, lambda: source.bars(symbol, start, target),
            lambda receipt: _bars(batch, receipt, symbol, calendar, listing, target),
            budget, attempts, backoff, save, clock_now)
        if reason:
            entry["status"] = reason
            for key in ("actual_sessions", "expected_sessions", "missing_dates"):
                entry.pop(key, None)
        else:
            entry["bars"], (status, actual, expected, missing), attempt_record = captured
            entry.update(status=status, actual_sessions=actual, expected_sessions=expected,
                         missing_dates=[day.isoformat() for day in missing])
            attempt_record["status"] = "CONSUMED"
        save()

    accepted = []
    identities = []
    identity_receipts = []
    coverage = []
    for item in instruments:
        symbol = item["provider_symbol"]
        entry = state["records"][symbol]
        coverage.append({"provider_symbol": symbol, "primary_stratum": item["primary_stratum"],
                         "status": entry["status"], "event_date": item["event_date"],
                         "stratum_evidence": item["stratum_evidence"],
                         "actual_sessions": entry.get("actual_sessions"),
                         "expected_sessions": entry.get("expected_sessions"),
                         "missing_dates": entry.get("missing_dates", []),
                         "attempt_count": len(entry["attempts"]),
                         "attempts": [{key: attempt[key] for key in ("phase", "status", "started_at",
                                       "finished_at", "elapsed_seconds", "error_type", "provider_code", "failure_reason")
                                       if key in attempt} for attempt in entry["attempts"]],
                         "reused_from": entry.get("reused_from"),
                         "reuse_rejections": entry.get("reuse_rejections", [])})
        if entry["status"] in SUCCESS:
            identities.append(_identity(batch, entry["identity"], symbol))
            identity_receipts.append(entry["identity"])
            accepted.append({**item, "captures": [entry["bars"]]})
    status = ("COMPLETE" if complete and len(accepted) == len(instruments)
              and all(row["status"] != "GAPPED" for row in coverage)
              else "PARTIAL" if accepted else "UNAVAILABLE")
    run = {"started_at": started, "finished_at": clock_now().isoformat(),
           "sdk_operation_attempts": budget.count, "stop_reason": budget.blocked(),
           "elapsed_seconds": round((clock_now() - current).total_seconds(), 3)}
    state["runs"].append(run)
    save()
    report = {"collection_version": PLAN_VERSION, "candidate_only": True,
              "target": str(target), "signature": signature, "status": status,
              "planned_slots": len(plan["records"]) if backfill else sum(plan["quotas"].values()),
              "evidenced_symbols": len(instruments), "missing_slots": missing_slots, "available_symbols": len(accepted),
              "complete_session_symbols": sum(row["status"] in {"FULL", "PARTIAL_LISTING"} for row in coverage),
              "coverage": coverage + blocked, "run": run, "candidate_manifest": None}
    if backfill:
        report.update(scope=SCOPE, roster_date=plan["roster_date"], runs=state["runs"],
                      reuse_candidates=reuse_audit)
    # Never advertise an earlier candidate as the output of a failed rebuild.
    write_json(batch / "collection_report.json", {**report, "status": "BUILD_PENDING"})
    if accepted:
        identity_path = batch / "identity.aggregate.json"
        write_json(identity_path, {"isError": False,
                                   "content": [{"type": "text", "text": json.dumps(identities, ensure_ascii=False)}]})
        write_json(batch / "capture.json", {
            "as_of": str(target), "source": "longbridge", "source_adapter": "longbridge_sdk",
            "source_endpoint": ENDPOINT, "collection_version": PLAN_VERSION,
            "plan_sha256": signature["plan_sha256"], "identity_source_captures": identity_receipts,
            "identity_capture": {"response": identity_path.name, "sha256": digest(identity_path)},
            "instruments": accepted,
        })
        try:
            build(batch, batch / "calendar.source.json")
            read_adjusted_manifest(batch / "manifest.json", target)
        except Exception:
            write_json(batch / "collection_report.json", {**report, "status": "BUILD_FAILED"})
            raise
        report["candidate_manifest"] = {"path": "manifest.json", "sha256": digest(batch / "manifest.json")}
    write_json(batch / "collection_report.json", report)
    return report


def collect(batch, plan, calendar_path, source, *, max_requests=80, interval=1.0, attempts=3,
            backoff=2.0, failure_limit=3, sleep=time.sleep, monotonic=time.monotonic,
            clock_now=now, allow_incomplete=False, reuse_batches=()):
    """Serial, per-run bounded requests. Resume the same frozen plan and calendar."""
    batch = Path(batch)
    batch.mkdir(parents=True, exist_ok=True)
    with (batch / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("pilot run is already locked") from exc
        return _run(batch, plan, Path(calendar_path), source, max_requests=max_requests,
                    interval=interval, attempts=attempts, backoff=backoff, failure_limit=failure_limit,
                    sleep=sleep, monotonic=monotonic, clock_now=clock_now, allow_incomplete=allow_incomplete,
                    reuse_batches=reuse_batches)
