"""Versioned shadow ``anchor_close`` contract for the ETF watchlist (V2.2 P2).

This module never writes a release, ``latest`` pointer, delivery evidence or a
Web-visible formal freshness field.  A candidate daily close batch is kept in a
separate shadow tree and can only pass an exact check against the Sina-anchored
unadjusted close of an accepted release.  Any missing, extra, basis-mismatched
or different close blocks the candidate; there is no voting and no splicing.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
import struct
from zoneinfo import ZoneInfo

from src.common.batch_release import atomic_json

SHANGHAI = ZoneInfo("Asia/Shanghai")
CONTRACT = "anchor_close/v1"
STUDY_CONTRACT = "anchor_close_study/v1"
PRICE_BASIS = "unadjusted"
SHADOW_DIRECTORY = "anchor_close"
SHADOW_VALIDATION_FILE = "validation.html"
SHADOW_SUMMARY_FILE = "validation.json"
CLOSE_DEADLINE = time(21, 45)
TUSHARE_URL = "https://api.tushare.pro"
TUSHARE_ROW_LIMIT = 5000
TUSHARE_QUERY = "ts_code,trade_date,close"
HEX64 = re.compile(r"[0-9a-f]{64}")
CODE = re.compile(r"[0-9]{6}")


class AnchorSourceError(ValueError):
    """A provider batch cannot be used without review."""


class AnchorUnavailable(AnchorSourceError):
    """The provider refused or could not supply the requested batch."""

    def __init__(self, message, *, provider, code=None):
        super().__init__(message)
        self.provider = provider
        self.code = code


def _canonical(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(payload):
    return sha256(_canonical(payload).encode()).hexdigest()


def _file_sha256(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def _iso_time(value):
    if value is None:
        value = datetime.now(SHANGHAI)
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        raise ValueError("anchor observed_at must include a timezone")
    return parsed.astimezone(SHANGHAI).isoformat()


def _price_text(value, *, code=None):
    try:
        price = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise AnchorSourceError(f"{code or 'close'}: invalid anchor price {value!r}") from exc
    if not price.is_finite() or price <= 0:
        raise AnchorSourceError(f"{code or 'close'}: anchor price must be finite and positive")
    return format(price, "f")


def _code_set_digest(codes):
    return sha256("\n".join(sorted(codes)).encode()).hexdigest()


def _closes_digest(closes):
    pairs = "\n".join(f"{code}={closes[code]}" for code in sorted(closes))
    return sha256(pairs.encode()).hexdigest()


def _market(code):
    return "sh" if code.startswith(("5", "6")) else "sz"


def build_anchor_batch(*, provider, endpoint, trade_date, observed_at, raw_sha256,
                       closes, price_basis=PRICE_BASIS, preview_only=False, extra=None):
    """Build one canonical ``anchor_close/v1`` batch from normalized closes."""
    trade_day = date.fromisoformat(str(trade_date))
    if not isinstance(provider, str) or not provider or not isinstance(endpoint, str) or not endpoint:
        raise AnchorSourceError("anchor provider and endpoint are required")
    if not isinstance(raw_sha256, str) or not HEX64.fullmatch(raw_sha256):
        raise AnchorSourceError("anchor raw response SHA-256 is required")
    clean = {}
    for code, price in closes.items():
        code = str(code)
        if not CODE.fullmatch(code):
            raise AnchorSourceError(f"invalid anchor ETF code: {code}")
        clean[code] = _price_text(price, code=code)
    codes = sorted(clean)
    batch = {
        "contract": CONTRACT,
        "provider": provider,
        "endpoint": endpoint,
        "trade_date": trade_day.isoformat(),
        "price_basis": price_basis,
        "observed_at": _iso_time(observed_at),
        "raw_sha256": raw_sha256,
        "code_set_sha256": _code_set_digest(codes),
        "closes_sha256": _closes_digest(clean),
        "codes": codes,
        "row_count": len(codes),
        "closes": clean,
        "preview_only": bool(preview_only),
    }
    if extra:
        batch.update(extra)
    return batch


def validate_anchor_batch(batch, *, require_formal=True):
    if not isinstance(batch, dict) or batch.get("contract") != CONTRACT:
        raise AnchorSourceError("not an anchor_close/v1 batch")
    if not isinstance(batch.get("provider"), str) or not batch["provider"]:
        raise AnchorSourceError("anchor provider is missing")
    if not isinstance(batch.get("endpoint"), str) or not batch["endpoint"]:
        raise AnchorSourceError("anchor endpoint is missing")
    trade_day = date.fromisoformat(str(batch.get("trade_date")))
    observed = datetime.fromisoformat(str(batch.get("observed_at")))
    if observed.tzinfo is None:
        raise AnchorSourceError("anchor observed_at lacks timezone")
    if not isinstance(batch.get("raw_sha256"), str) or not HEX64.fullmatch(batch["raw_sha256"]):
        raise AnchorSourceError("anchor raw SHA-256 is missing")
    codes, closes = batch.get("codes"), batch.get("closes")
    if not isinstance(codes, list) or not isinstance(closes, dict):
        raise AnchorSourceError("anchor codes or closes are missing")
    if codes != sorted(set(codes)) or set(codes) != set(closes):
        raise AnchorSourceError("anchor codes and closes are not a canonical code set")
    if any(not isinstance(code, str) or not CODE.fullmatch(code) for code in codes):
        raise AnchorSourceError("anchor contains an invalid ETF code")
    clean = {code: _price_text(closes[code], code=code) for code in codes}
    if clean != closes:
        raise AnchorSourceError("anchor closes are not in canonical decimal text")
    if batch.get("row_count") != len(codes):
        raise AnchorSourceError("anchor row count does not match the code set")
    if batch.get("code_set_sha256") != _code_set_digest(codes):
        raise AnchorSourceError("anchor code set SHA-256 mismatch")
    if batch.get("closes_sha256") != _closes_digest(closes):
        raise AnchorSourceError("anchor closes SHA-256 mismatch")
    if require_formal:
        if batch.get("preview_only"):
            raise AnchorSourceError("preview snapshot is not a formal anchor close")
        if batch.get("price_basis") != PRICE_BASIS:
            raise AnchorSourceError("anchor price basis must be unadjusted")
    return {
        "trade_date": trade_day.isoformat(),
        "observed_at": observed.isoformat(),
        "code_count": len(codes),
    }


def coverage(batch, expected_codes):
    expected = set(expected_codes)
    present = set(batch.get("codes") or ())
    return {
        "expected": len(expected),
        "candidate": len(present),
        "missing": sorted(expected - present),
        "extra": sorted(present - expected),
        "complete": expected == present,
    }


def _column_index(fields, names):
    index = {str(name): position for position, name in enumerate(fields)}
    missing = [name for name in names if name not in index]
    if missing:
        raise AnchorSourceError(f"TuShare response missing fields: {missing}")
    return index


def parse_tushare_fund_daily(raw_bytes, *, trade_date, expected_codes, observed_at=None):
    """Parse one TuShare fund_daily response, preserving its raw digest."""
    try:
        payload = json.loads(raw_bytes)
    except (TypeError, ValueError) as exc:
        raise AnchorSourceError("TuShare response is not valid JSON") from exc
    if payload.get("code") != 0:
        raise AnchorUnavailable(
            f"TuShare API code {payload.get('code')}: {payload.get('msg', '')}",
            provider="tushare", code=payload.get("code"),
        )
    data = payload.get("data") or {}
    fields, items = data.get("fields"), data.get("items")
    if not isinstance(fields, list) or not isinstance(items, list):
        raise AnchorSourceError("TuShare response has no tabular data")
    if len(items) >= TUSHARE_ROW_LIMIT:
        raise AnchorSourceError("TuShare hit the 5,000-row limit; result may be truncated")
    columns = _column_index(fields, ("ts_code", "trade_date", "close"))
    expected = set(expected_codes)
    closes = {}
    target = str(trade_date).replace("-", "")
    for row in items:
        symbol = str(row[columns["ts_code"]]).strip()
        code, _, exchange = symbol.partition(".")
        if not code or exchange not in {"SH", "SZ"}:
            continue
        if code not in expected:
            continue
        if str(row[columns["trade_date"]]) != target:
            raise AnchorSourceError("TuShare returned another trade_date in the batch")
        if exchange != _market(code).upper():
            raise AnchorSourceError(f"TuShare exchange mismatch for {code}: {exchange}")
        if code in closes:
            raise AnchorSourceError(f"TuShare duplicate code: {code}")
        closes[code] = row[columns["close"]]
    batch = build_anchor_batch(
        provider="tushare", endpoint="fund_daily", trade_date=trade_date,
        observed_at=observed_at, raw_sha256=sha256(raw_bytes).hexdigest(), closes=closes,
        extra={"expected_code_count": len(expected),
               "complete": set(closes) == expected, "request_count": 1},
    )
    return batch


def fetch_tushare_fund_daily(trade_date, token, *, post=None, timeout=30):
    """Request one fund_daily page; the caller owns token loading and retention."""
    if post is None:
        import requests
        post = requests.post
    body = {
        "api_name": "fund_daily",
        "token": token,
        "params": {"trade_date": str(trade_date).replace("-", "")},
        "fields": TUSHARE_QUERY,
    }
    response = post(TUSHARE_URL, json=body, timeout=timeout)
    if hasattr(response, "raise_for_status"):
        response.raise_for_status()
    raw = response.content
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise AnchorSourceError("TuShare response is not valid JSON") from exc
    if payload.get("code") != 0:
        raise AnchorUnavailable(
            f"TuShare API code {payload.get('code')}: {payload.get('msg', '')}",
            provider="tushare", code=payload.get("code"),
        )
    return raw


def _tdx_path(root, code):
    market = _market(code)
    name = f"{market}{code}.day"
    for prefix in (Path("vipdoc") / market / "lday", Path(market) / "lday", Path("lday"), Path()):
        path = Path(root) / prefix / name
        if path.is_file():
            return path
    return None


def parse_tdx_day(raw):
    """Parse the official-sized little-endian .day records (32 bytes each)."""
    if not raw or len(raw) % 32:
        raise AnchorSourceError("invalid TDX .day record length")
    rows = []
    for day, open_, high, low, close, amount, volume, reserved in struct.iter_unpack(
            "<IIIIIfII", raw):
        try:
            trade_day = date(int(str(day)[:4]), int(str(day)[4:6]), int(str(day)[6:8]))
        except ValueError as exc:
            raise AnchorSourceError("invalid TDX .day date") from exc
        rows.append({"date": trade_day, "open": open_, "high": high, "low": low,
                     "close": close, "amount": amount, "volume": volume, "reserved": reserved})
    if not rows:
        raise AnchorSourceError("empty TDX .day file")
    dates = [row["date"] for row in rows]
    if len(set(dates)) != len(dates) or dates != sorted(dates):
        raise AnchorSourceError("TDX .day dates are duplicated or unordered")
    return rows


def load_tdx_anchor(root, *, trade_date, expected_codes, price_scale=Decimal("0.001"),
                    observed_at=None):
    """Read target-day ETF closes from a local TDX style package.

    ``price_scale`` is explicit: ETF day files may use a 0.001 yuan unit, which
    must not be borrowed from the industry-index divisor convention.
    """
    target = date.fromisoformat(str(trade_date))
    if price_scale <= 0:
        raise AnchorSourceError("TDX price scale must be positive")
    closes = {}
    file_manifest = []
    for code in sorted(set(expected_codes)):
        path = _tdx_path(root, code)
        if path is None:
            continue
        raw = path.read_bytes()
        file_manifest.append(f"{code}:{sha256(raw).hexdigest()}")
        for row in parse_tdx_day(raw):
            if row["date"] != target:
                continue
            closes[code] = Decimal(row["close"]) * price_scale
            break
    aggregate = sha256("\n".join(sorted(file_manifest)).encode()).hexdigest()
    batch = build_anchor_batch(
        provider="tdx", endpoint="vipdoc_lday_day", trade_date=trade_date,
        observed_at=observed_at, raw_sha256=aggregate, closes=closes,
        extra={"expected_code_count": len(set(expected_codes)),
               "complete": set(closes) == set(expected_codes),
               "price_scale": str(price_scale), "files": len(file_manifest),
               "request_count": 0},
    )
    return batch


def eastmoney_preview(rows, *, trade_date, expected_codes, observed_at, raw_sha256):
    """Build an explicitly preview-only snapshot batch (never a final close proof)."""
    closes = {}
    observed_dates = defaultdict(int)
    for row in rows:
        code = str(row.get("fund_code") or row.get("code") or "")
        if code not in set(expected_codes):
            continue
        day = str(row.get("date") or row.get("trade_date") or "")[:10]
        if day:
            observed_dates[day] += 1
        if day != str(trade_date):
            continue
        value = row.get("close", row.get("latest_price"))
        if value is None or str(value).strip() in {"", "-", "nan", "NaN"}:
            continue
        closes[code] = value
    return build_anchor_batch(
        provider="eastmoney", endpoint="fund_etf_spot_em", trade_date=trade_date,
        observed_at=observed_at, raw_sha256=raw_sha256, closes=closes,
        price_basis="snapshot_last_price", preview_only=True,
        extra={"expected_code_count": len(set(expected_codes)),
               "complete": set(closes) == set(expected_codes), "request_count": 1,
               "actual_date_counts": dict(sorted(observed_dates.items()))},
    )


def load_sina_anchor(version_path, trade_date):
    """Read the legacy Sina unadjusted close anchor from one accepted release."""
    import pandas as pd

    path = Path(version_path) / "sina_daily.parquet"
    frame = pd.read_parquet(path)
    required = {"fund_code", "date", "close", "price_provider", "price_endpoint",
                "series_price_basis"}
    if not required.issubset(frame.columns):
        raise AnchorSourceError("Sina anchor parquet lacks source identity columns")
    hits = frame.loc[frame["date"].astype(str).str[:10].eq(str(trade_date))].copy()
    if hits.empty:
        raise AnchorSourceError(f"Sina anchor has no rows for {trade_date}")
    if hits["fund_code"].astype(str).duplicated().any():
        raise AnchorSourceError("Sina anchor has duplicate fund codes")
    if not (hits["price_provider"].astype(str).eq("sina").all()
            and hits["price_endpoint"].astype(str).eq("fund_etf_hist_sina").all()
            and hits["series_price_basis"].astype(str).eq("unadjusted").all()):
        raise AnchorSourceError("Sina anchor has a different provider or price basis")
    return {
        str(code).zfill(6): _price_text(close, code=str(code))
        for code, close in zip(hits["fund_code"], hits["close"])
    }


def compare_anchor_batch(batch, sina_closes, expected_codes=None):
    """Exact all-or-nothing comparison against the Sina unadjusted anchor."""
    if batch.get("preview_only") or batch.get("price_basis") != PRICE_BASIS:
        return {
            "contract": CONTRACT, "status": "NOT_COMPARABLE",
            "reason": "preview_only_or_price_basis",
            "trade_date": batch.get("trade_date"), "provider": batch.get("provider"),
            "expected_count": len(expected_codes or sina_closes),
            "candidate_count": len(batch.get("closes") or {}),
            "missing": [], "extra": [], "differences": [],
            "publish_blocked": True,
        }
    validate_anchor_batch(batch, require_formal=True)
    expected = set(expected_codes if expected_codes is not None else sina_closes)
    anchor_codes = set(batch["codes"])
    sina_codes = set(sina_closes)
    missing = sorted(expected - anchor_codes)
    extra = sorted(anchor_codes - expected)
    missing_sina = sorted(expected - sina_codes)
    if missing or extra or missing_sina:
        status = "INCOMPLETE"
        differences = []
    else:
        differences = []
        for code in sorted(expected):
            anchor_value = Decimal(batch["closes"][code])
            sina_value = Decimal(str(sina_closes[code]))
            if anchor_value != sina_value:
                differences.append({
                    "code": code, "sina_close": str(sina_value),
                    "anchor_close": str(anchor_value),
                    "delta": str(anchor_value - sina_value),
                })
        status = "CONFLICT" if differences else "PASS"
    max_abs = max((abs(Decimal(row["delta"])) for row in differences), default=Decimal(0))
    return {
        "contract": CONTRACT, "status": status,
        "trade_date": batch["trade_date"], "provider": batch["provider"],
        "endpoint": batch["endpoint"], "price_basis": batch["price_basis"],
        "observed_at": batch["observed_at"], "raw_sha256": batch["raw_sha256"],
        "code_set_sha256": batch["code_set_sha256"],
        "expected_count": len(expected), "candidate_count": len(anchor_codes),
        "missing": missing, "extra": extra, "missing_sina": missing_sina,
        "differences": differences, "diff_count": len(differences),
        "max_abs_diff": format(max_abs, "f"),
        "publish_blocked": status != "PASS",
        "exact_match": status == "PASS",
    }


def shadow_batch_directory(state, batch):
    observed = datetime.fromisoformat(batch["observed_at"]).strftime("%Y%m%dT%H%M%S")
    digest = _digest(batch)[:12]
    return (Path(state) / SHADOW_DIRECTORY / "shadow" / batch["trade_date"]
            / batch["provider"] / f"{observed}-{digest}")


def record_shadow_batch(state, batch, raw_bytes=None):
    """Write an immutable shadow batch; never touch versions/latest."""
    validate_anchor_batch(batch, require_formal=False)
    directory = shadow_batch_directory(state, batch)
    if directory.exists():
        existing = json.loads((directory / "batch.json").read_text(encoding="utf-8"))
        if existing != batch:
            raise AnchorSourceError("shadow batch directory exists with different content")
        return directory
    directory.mkdir(parents=True)
    if raw_bytes is not None:
        if sha256(raw_bytes).hexdigest() != batch["raw_sha256"]:
            raise AnchorSourceError("shadow raw bytes do not match the batch digest")
        (directory / "raw").write_bytes(raw_bytes)
    atomic_json(directory / "batch.json", batch)
    return directory


def record_comparison(state, batch, comparison):
    directory = shadow_batch_directory(state, batch)
    design = (directory / "comparison.json")
    if design.exists():
        if json.loads(design.read_text(encoding="utf-8")) != comparison:
            raise AnchorSourceError("comparison already exists with different content")
        return design
    atomic_json(design, comparison)
    return design


def shadow_records(state):
    """Yield (batch, comparison-or-None) from the shadow tree, newest last."""
    root = Path(state) / SHADOW_DIRECTORY / "shadow"
    for path in sorted(root.glob(f"*/*/*/batch.json")):
        try:
            batch = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        comparison_path = path.with_name("comparison.json")
        comparison = None
        if comparison_path.is_file():
            try:
                comparison = json.loads(comparison_path.read_text(encoding="utf-8"))
            except ValueError:
                comparison = None
        yield batch, comparison


def _calendar_days(calendar):
    """Return sorted ISO trading days for a SessionCalendar-like object."""
    if calendar is None:
        return None
    values = calendar.days if hasattr(calendar, "days") else calendar
    result = []
    for value in values:
        if isinstance(value, datetime):
            value = value.date()
        result.append(value.isoformat() if hasattr(value, "isoformat") else str(value))
    return sorted(set(result))


def _aggregate_comparison_status(statuses):
    """One mutually exclusive day status: blocking outcomes dominate PASS."""
    statuses = set(statuses)
    for status in ("CONFLICT", "INCOMPLETE", "NOT_COMPARABLE"):
        if status in statuses:
            return status
    if statuses and statuses == {"PASS"}:
        return "PASS"
    return "NO_COMPARISON" if not statuses else "UNKNOWN"


def _study_for_provider(provider, records, dates, action, calendar_days, required_sessions):
    by_date = defaultdict(list)
    for batch, comparison in records:
        if batch.get("provider") == provider:
            by_date[batch["trade_date"]].append((batch, comparison))
    if dates is None:
        observed = sorted(by_date)
        if calendar_days is not None and observed:
            window = [day for day in calendar_days if day <= observed[-1]][-required_sessions:]
        else:
            window = observed
    else:
        window = [str(day) for day in dates]
    duplicates = sorted({day for day in window if window.count(day) > 1})
    window = sorted(set(window))
    calendar_set = set(calendar_days) if calendar_days is not None else None
    non_session_dates = sorted(set(window) - calendar_set) if calendar_set is not None else []
    if calendar_days is not None and window and not non_session_dates:
        missing_session_dates = [
            day for day in calendar_days
            if window[0] <= day <= window[-1] and day not in window
        ]
        contiguous = not missing_session_dates
    else:
        missing_session_dates = []
        contiguous = False if calendar_days is not None else None
    observed_dates = [day for day in window if by_date.get(day)]
    missing_observation_dates = [day for day in window if not by_date.get(day)]
    days = []
    for day in window:
        candidates = by_date.get(day, [])
        complete = [batch for batch, _ in candidates if batch.get("complete")]
        complete_times = [datetime.fromisoformat(batch["observed_at"]) for batch in complete]
        first = min(complete_times) if complete_times else None
        ordered_complete = sorted(complete, key=lambda batch: batch["observed_at"])
        first_digest = ordered_complete[0]["closes_sha256"] if ordered_complete else None
        next_day_revised = any(
            batch["closes_sha256"] != first_digest
            and datetime.fromisoformat(batch["observed_at"]).date() > date.fromisoformat(day)
            for batch in ordered_complete[1:]
        )
        deadline = datetime.combine(date.fromisoformat(day), CLOSE_DEADLINE, SHANGHAI)
        comparisons = [cmp for _, cmp in candidates if cmp]
        statuses = sorted({str(cmp.get("status")) for cmp in comparisons})
        status = _aggregate_comparison_status(statuses)
        days.append({
            "trade_date": day,
            "observed": bool(candidates),
            "complete": bool(complete),
            "first_complete_at": first.isoformat() if first else None,
            "ready_before_deadline": bool(first and first <= deadline),
            "closes_digests": sorted({batch["closes_sha256"] for batch in complete}),
            "revised": len({batch["closes_sha256"] for batch in complete}) > 1,
            "next_day_revised": next_day_revised,
            "comparison_statuses": statuses,
            "status": status,
            "pass": status == "PASS",
            "conflict": status == "CONFLICT",
            "corporate_action_date": day in action,
            "corporate_action_conflict": day in action and status == "CONFLICT",
            "request_count": sum(int(batch.get("request_count", 0)) for batch, _ in candidates),
        })
    missing_complete_dates = [day["trade_date"] for day in days if not day["complete"]]
    coverage = {
        "required_sessions": required_sessions,
        "window_sessions": len(window),
        "calendar_verified": calendar_days is not None,
        "contiguous_sessions": contiguous,
        "missing_session_dates": missing_session_dates,
        "non_session_dates": non_session_dates,
        "missing_observation_dates": missing_observation_dates,
        "missing_complete_dates": missing_complete_dates,
        "duplicate_dates": duplicates,
        "complete": bool(
            contiguous is True and len(window) >= required_sessions
            and not missing_observation_dates and not missing_complete_dates
        ),
    }
    first_times = [day["first_complete_at"] for day in days if day["first_complete_at"]]
    return {
        "contract": STUDY_CONTRACT,
        "provider": provider,
        "dates": days,
        "first_complete_window": [min(first_times), max(first_times)] if first_times else None,
        "coverage": coverage,
        "totals": {
            "sessions": len(window),
            "observed_days": len(observed_dates),
            "complete_days": sum(day["complete"] for day in days),
            "ready_before_deadline_days": sum(day["ready_before_deadline"] for day in days),
            "revised_days": sum(day["revised"] for day in days),
            "next_day_revised_days": sum(day["next_day_revised"] for day in days),
            "conflict_days": sum(day["conflict"] for day in days),
            "pass_days": sum(day["pass"] for day in days),
            "incomplete_days": sum(day["status"] == "INCOMPLETE" for day in days),
            "corporate_action_conflict_days": sum(
                day["corporate_action_conflict"] for day in days
            ),
            "request_count": sum(day["request_count"] for day in days),
        },
    }


def study_summary(state=None, *, records=None, dates=None, action_dates=(),
                  provider=None, calendar=None, required_sessions=20):
    """Aggregate the 20-session shadow study from immutable comparisons.

    Providers are never pooled. ``by_provider`` always contains one independent
    summary per provider; a single provider also exposes its fields at top
    level for convenience. A day has exactly one blocking-first ``status`` so
    PASS and CONFLICT cannot be counted twice. Pass ``calendar`` to verify
    consecutive trading-session coverage and missing dates; without a calendar
    coverage is explicitly left unverified.
    """
    records = list(records if records is not None else shadow_records(state))
    available = sorted({batch.get("provider") for batch, _ in records})
    if provider is not None:
        providers = [provider]
    else:
        providers = available
    calendars = _calendar_days(calendar)
    action = {str(day) for day in action_dates}
    by_provider = {
        name: _study_for_provider(
            name, records, dates, action, calendars, required_sessions,
        )
        for name in providers
    }
    result = {
        "contract": STUDY_CONTRACT,
        "provider_filter": provider,
        "providers": providers,
        "mixed_providers": len(providers) > 1,
        "by_provider": by_provider,
    }
    if len(providers) == 1:
        result.update(by_provider[providers[0]])
    return result


def render_validation_html(summary, comparisons):
    """Render the separate shadow board; the Sina-anchored release is untouched."""
    rows = []
    for comparison in comparisons:
        differences = "".join(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                escape(str(item["code"])), escape(str(item["sina_close"])),
                escape(str(item["anchor_close"])), escape(str(item["delta"])),
            )
            for item in comparison.get("differences", [])
        )
        if not differences:
            differences = '<tr><td colspan="4">无逐只差异（仅完整同口径时逐只比价）</td></tr>'
        rows.append(
            "<section><h2>{provider} · {endpoint} · {status}</h2>"
            "<p>trade_date {trade_date} · price_basis {basis} · observed_at {observed}</p>"
            "<p>expected {expected} · candidate {candidate} · compared diffs {diffs}</p>"
            "<p>raw_sha256 <code>{raw}</code></p>"
            "<table><thead><tr><th>代码</th><th>新浪未复权收盘</th><th>候选收盘</th>"
            "<th>差值</th></tr></thead><tbody>{differences}</tbody></table></section>".format(
                provider=escape(str(comparison.get("provider"))),
                endpoint=escape(str(comparison.get("endpoint"))),
                status=escape(str(comparison.get("status"))),
                trade_date=escape(str(comparison.get("trade_date"))),
                basis=escape(str(comparison.get("price_basis"))),
                observed=escape(str(comparison.get("observed_at"))),
                expected=escape(str(comparison.get("expected_count"))),
                candidate=escape(str(comparison.get("candidate_count"))),
                diffs=escape(str(comparison.get("diff_count"))),
                raw=escape(str(comparison.get("raw_sha256"))),
                differences=differences,
            )
        )
    if summary.get("mixed_providers"):
        headline = "".join(
            f"<p><strong>{escape(str(name))}</strong> · sessions "
            f"{escape(str(part.get('totals', {}).get('sessions', 0)))} · pass "
            f"{escape(str(part.get('totals', {}).get('pass_days', 0)))} · conflicts "
            f"{escape(str(part.get('totals', {}).get('conflict_days', 0)))} · "
            f"coverage complete {escape(str(part.get('coverage', {}).get('complete', False)))}</p>"
            for name, part in summary.get("by_provider", {}).items()
        )
    else:
        totals = summary.get("totals", {})
        headline = (
            f"<p>sessions {escape(str(totals.get('sessions', 0)))} · complete "
            f"{escape(str(totals.get('complete_days', 0)))} · ready before 21:45 "
            f"{escape(str(totals.get('ready_before_deadline_days', 0)))} · conflicts "
            f"{escape(str(totals.get('conflict_days', 0)))} · pass "
            f"{escape(str(totals.get('pass_days', 0)))} · coverage complete "
            f"{escape(str(summary.get('coverage', {}).get('complete', False)))}</p>"
        )
    return (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<title>ETF 观察池 · 锚定收盘校验（影子）</title>"
        "<style>body{font-family:-apple-system,BlinkMacSystemFont,'PingFang SC',sans-serif;"
        "max-width:1100px;margin:32px auto;padding:0 18px;color:#1f2d3d}"
        "table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #dde8ed;"
        "padding:6px;text-align:left;font-size:13px}section{margin:22px 0}"
        "code{font-size:11px;word-break:break-all}</style></head><body>"
        "<h1>ETF 观察池 · 锚定收盘校验（影子看板）</h1>"
        "<p>此页只读影子数据：不进入 latest，不标记正式新鲜，不触发 GridTrading，"
        "也不改旧版新浪锚定看板。<a href=\"../\">返回正式看板（新浪锚定）</a></p>"
        + headline
        + "".join(rows) + "</body></html>"
    )


def write_validation_report(state, *, dates=None, action_dates=(), calendar=None,
                            required_sessions=20):
    """Write the separate shadow report tree; callers never publish it."""
    records = list(shadow_records(state))
    summary = study_summary(
        records=records, dates=dates, action_dates=action_dates,
        calendar=calendar, required_sessions=required_sessions,
    )
    comparisons = [comparison for _, comparison in records if comparison]
    directory = Path(state) / SHADOW_DIRECTORY
    directory.mkdir(parents=True, exist_ok=True)
    atomic_json(directory / SHADOW_SUMMARY_FILE,
                {"summary": summary, "comparisons": comparisons})
    html_path = directory / SHADOW_VALIDATION_FILE
    temporary = html_path.with_name(f".{html_path.name}.tmp")
    temporary.write_text(render_validation_html(summary, comparisons), encoding="utf-8")
    temporary.replace(html_path)
    return {"summary": directory / SHADOW_SUMMARY_FILE, "html": html_path}
