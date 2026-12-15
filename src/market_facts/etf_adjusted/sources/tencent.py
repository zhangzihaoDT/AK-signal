"""Tencent ETF raw/qfq source adapter, archive reader and diff scanner."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path
import time
from uuid import uuid4

import requests

from ..io import checked_archive, rel, sha256, utc_now, write_json
from .http import HEADERS, archive_request

TENCENT = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"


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
        checked_archive(out, saved["response"], saved["sha256"])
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
            record.update(response=rel(path, out), sha256=sha256(path), bytes=len(response.content))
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


def _fetch_mode(
    *,
    session,
    symbol: str,
    mode: str,
    start: str,
    end: str,
    archive_dir: Path,
    ledger: dict,
    offline: bool,
    interval: float,
    page_limit: int,
):
    tx = tx_symbol(symbol)
    adjustment = {"raw": "", "qfq": "qfq"}[mode]
    closes: dict[str, Decimal] = {}
    captures = []
    next_end = end
    page = 0
    while True:
        page += 1
        if page > 50:
            raise ValueError(f"{symbol} {mode}: too many history pages")
        params = {
            "_var": "kline_day" + adjustment,
            "param": f"{tx},day,{start},{next_end},{page_limit},{adjustment}",
        }
        body, record = archive_request(
            session,
            archive_dir,
            ledger,
            f"tencent.{mode}.{page}",
            "GET",
            TENCENT,
            data=params,
            headers=HEADERS,
            relative=f"raw/{mode}_{page:02d}.json",
            offline=offline,
            interval=interval,
        )
        fields = decode_tencent(body.decode("utf-8"), tx)
        if mode == "raw":
            field = "day"
            explicit = False
        elif "qfqday" in fields:
            field = "qfqday"
            explicit = True
        elif "day" in fields:
            field = "day"
            explicit = False
        else:
            raise ValueError(f"{symbol} {mode}: price field missing")
        rows = rows_to_closes(fields[field], start, next_end)
        if not rows:
            raise ValueError(f"{symbol} {mode}: empty response for {start}..{next_end}")
        for day, price in rows.items():
            if day in closes:
                raise ValueError(f"{symbol} {mode}: duplicate close on {day}")
            closes[day] = price
        earliest = min(rows)
        captures.append({
            **record,
            "mode": mode,
            "segment": [start, next_end],
            "field": field,
            "explicit_qfq": explicit,
            "rows_in_file": len(fields[field]),
            "rows_in_segment": len(rows),
            "fields": list(fields),
        })
        if earliest <= start:
            break
        next_end_date = date.fromisoformat(earliest) - timedelta(days=1)
        next_end = next_end_date.isoformat()
        if next_end >= earliest:
            raise ValueError(f"{symbol} {mode}: pagination made no progress")
    return closes, {
        "mode": mode,
        "field": captures[0]["field"],
        "explicit_qfq": captures[0]["explicit_qfq"],
        "captures": captures,
        "first_date": min(closes),
        "last_date": max(closes),
        "rows": len(closes),
    }


def collect_tencent_history(
    symbol: str,
    start: str,
    end: str,
    archive_dir: Path,
    *,
    session,
    offline: bool = False,
    interval: float = 0.1,
    page_limit: int = 2000,
):
    """Collect full-history Tencent day and qfq responses for one ETF."""
    symbol = symbol.upper()
    tx_symbol(symbol)
    if date.fromisoformat(start) > date.fromisoformat(end):
        raise ValueError("history start is after end")
    archive_dir = Path(archive_dir)
    archive_dir.mkdir(parents=True, exist_ok=True)
    ledger_path = archive_dir / "transport.json"
    ledger = json.loads(ledger_path.read_text(encoding="utf-8")) if ledger_path.is_file() else {}
    raw, raw_meta = _fetch_mode(
        session=session, symbol=symbol, mode="raw", start=start, end=end,
        archive_dir=archive_dir, ledger=ledger, offline=offline,
        interval=interval, page_limit=page_limit,
    )
    qfq, qfq_meta = _fetch_mode(
        session=session, symbol=symbol, mode="qfq", start=start, end=end,
        archive_dir=archive_dir, ledger=ledger, offline=offline,
        interval=interval, page_limit=page_limit,
    )
    write_json(ledger_path, ledger)
    return {
        "symbol": symbol,
        "start": start,
        "end": end,
        "raw": raw,
        "qfq": qfq,
        "raw_meta": raw_meta,
        "qfq_meta": qfq_meta,
        "archive_dir": str(archive_dir),
    }


def scan_adjustment_differences(
    raw: dict[str, Decimal],
    qfq: dict[str, Decimal],
    *,
    sessions: list[str] | None = None,
    start: str | None = None,
    end: str | None = None,
):
    """Compare Tencent raw and qfq closes and classify adjustment evidence."""
    raw_dates = set(raw)
    qfq_dates = set(qfq)
    common = sorted(raw_dates & qfq_dates)
    differences = [
        day for day in common
        if raw[day] is not None and qfq[day] is not None and raw[day] != qfq[day]
    ]
    expected = []
    if sessions is not None and start and end:
        expected = [day for day in sessions if start <= day <= end]
    missing_raw = sorted(set(expected) - raw_dates) if expected else []
    missing_qfq = sorted(set(expected) - qfq_dates) if expected else []
    insufficient = (
        not raw or not qfq or raw_dates != qfq_dates
        or bool(missing_raw) or bool(missing_qfq)
    )
    if not raw or not qfq:
        status = "INSUFFICIENT_DATA"
    elif insufficient:
        status = "INSUFFICIENT_DATA"
    elif differences:
        status = "EVENT_CANDIDATE"
    else:
        status = "NO_EVENT_CANDIDATE"

    intervals = []
    formatted = []
    if differences:
        if sessions:
            position = {day: index for index, day in enumerate(sessions)}
            ordered = sorted((day for day in differences if day in position), key=position.get)
        else:
            position = {day: index for index, day in enumerate(common)}
            ordered = differences
        current = []
        for day in ordered:
            if not current:
                current = [day]
                continue
            previous_index = position.get(current[-1])
            this_index = position.get(day)
            contiguous = (
                previous_index is not None and this_index is not None
                and this_index == previous_index + 1
            )
            if contiguous:
                current.append(day)
            else:
                intervals.append(current)
                current = [day]
        if current:
            intervals.append(current)
        for group in intervals:
            max_diff = max(
                abs(raw[day] - qfq[day]) for day in group
                if raw.get(day) is not None and qfq.get(day) is not None
            )
            last_index = position.get(group[-1])
            candidate_event_date = None
            if sessions and last_index is not None and last_index + 1 < len(sessions):
                candidate_event_date = sessions[last_index + 1]
            formatted.append({
                "start": group[0],
                "end": group[-1],
                "sessions": len(group),
                "max_abs_difference": str(max_diff),
                "first_raw": str(raw[group[0]]) if group[0] in raw else None,
                "first_qfq": str(qfq[group[0]]) if group[0] in qfq else None,
                "last_raw": str(raw[group[-1]]) if group[-1] in raw else None,
                "last_qfq": str(qfq[group[-1]]) if group[-1] in qfq else None,
                "candidate_event_session_after_interval": candidate_event_date,
            })
    return {
        "classification": status,
        "raw_dates": len(raw_dates),
        "qfq_dates": len(qfq_dates),
        "common_dates": len(common),
        "first_date": min(common) if common else None,
        "last_date": max(common) if common else None,
        "missing_in_raw": sorted(qfq_dates - raw_dates),
        "missing_in_qfq": sorted(raw_dates - qfq_dates),
        "missing_expected_in_raw": missing_raw[:100],
        "missing_expected_in_qfq": missing_qfq[:100],
        "close_differences": len(differences),
        "max_abs_difference": (
            str(max(abs(raw[day] - qfq[day]) for day in differences))
            if differences else "0"
        ),
        "difference_intervals": formatted,
    }


__all__ = [
    "TENCENT",
    "collect_tencent_history",
    "decode_tencent",
    "fetch_tencent",
    "price_attempt_ok",
    "read_tencent_capture",
    "rows_to_closes",
    "scan_adjustment_differences",
    "tencent_params",
    "tx_symbol",
]
