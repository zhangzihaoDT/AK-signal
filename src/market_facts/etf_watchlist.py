"""ETF watchlist identity, corporate-action terms, and adjusted-price metrics.

This module is deliberately deterministic and offline.  It does not fetch data
and it does not publish a production price asset.  The collector/build script
uses these helpers to freeze a watchlist, parse issuer notices, and calculate
moving-average facts from an explicitly anchored adjusted close series.
"""
from __future__ import annotations

import calendar
import csv
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext
import hashlib
import json
from pathlib import Path
import re
from typing import Mapping, Sequence

TICK = Decimal("0.001")
ACTION_TITLE = re.compile(r"分红|收益分配|份额.{0,2}(?:折算|拆分|分拆|合并)")
WATCHLIST_STATUS = "200日窗口缺价"
REQUIRED_COLUMNS = ("代码", "ETF简称", "现价", "MA1", "MA30", "MA50", "MA200", "偏离MA200", "状态")
MA_WINDOWS = (30, 50, 200, 250)


def digest(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_json(path: Path):
    return json.loads(Path(path).read_bytes())


def canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")


def _iso(value: str) -> str:
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("date must be ISO YYYY-MM-DD")
    return value


def _decimal(value: str) -> Decimal | None:
    text = (value or "").strip()
    if not text:
        return None
    number = Decimal(text)
    if not number.is_finite():
        raise ValueError("non-finite metric")
    return number


def parse_watchlist_csv(path: Path) -> list[dict]:
    """Read the exported metrics CSV without repairing or deduplicating it."""
    path = Path(path)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or not set(REQUIRED_COLUMNS) <= set(reader.fieldnames):
            raise ValueError("watchlist metrics CSV schema is incomplete")
        rows = list(reader)
    if not rows:
        raise ValueError("watchlist metrics CSV is empty")
    seen = set()
    result = []
    for rank, row in enumerate(rows, 1):
        code = (row.get("代码") or "").strip()
        if not re.fullmatch(r"\d{6}", code):
            raise ValueError(f"invalid watchlist code: {code!r}")
        if code in seen:
            raise ValueError(f"duplicate watchlist code: {code}")
        seen.add(code)
        name = (row.get("ETF简称") or "").strip()
        if not name:
            raise ValueError(f"empty watchlist name: {code}")
        result.append({
            "rank": rank,
            "code": code,
            "watchlist_name": name,
            "original_status": (row.get("状态") or "").strip(),
            "original_metrics": {key: (row.get(key) or "").strip() for key in REQUIRED_COLUMNS[2:]},
        })
    return result


def resolve_listing(code: str, exchange: str, roster: Mapping[str, dict],
                    sse_listing: Mapping[str, dict]) -> dict:
    """Return the frozen exchange/roster listing date and its local evidence."""
    row = roster.get(code)
    if row is None:
        raise ValueError(f"watchlist code absent from ETF Master: {code}")
    if row["exchange"] != exchange:
        raise ValueError(f"exchange mismatch for {code}")
    listing = (row.get("listing_date") or "").strip()
    if listing:
        evidence = (
            "https://fund.szse.cn/marketdata/fundslist/index.html"
            if exchange == "SZSE"
            else "ETF Master roster snapshot 2026-11-27"
        )
        source = "exchange_roster"
    else:
        sse = sse_listing.get(code)
        if not sse:
            raise ValueError(f"no verified listing evidence for {code}")
        listing = (sse.get("listing_date") or "").strip()
        evidence = (sse.get("listing_evidence") or "").strip()
        source = "sse_official_supplement"
    _iso(listing)
    if not evidence.startswith("https://"):
        raise ValueError(f"listing evidence must be an https URL: {code}")
    return {"listing_date": listing, "listing_evidence": evidence,
            "listing_source": source}


def freeze_watchlist(metrics_path: Path, roster_path: Path, roster_manifest_path: Path,
                     sse_listing_path: Path, target: str) -> dict:
    """Freeze the input order, identity mapping, and listing evidence."""
    target = _iso(target)
    metrics_path = Path(metrics_path)
    records = parse_watchlist_csv(metrics_path)
    roster_manifest = read_json(Path(roster_manifest_path))
    expected_roster_sha = roster_manifest["sha256"]["roster.csv"]
    if digest(roster_path) != expected_roster_sha:
        raise ValueError("ETF Master roster hash mismatch")
    with Path(roster_path).open(encoding="utf-8-sig", newline="") as stream:
        roster_rows = list(csv.DictReader(stream))
    roster = {row["fund_code"]: row for row in roster_rows}
    if len(roster) != len(roster_rows) or len(roster) != 1719:
        raise ValueError("unexpected ETF Master roster denominator")
    with Path(sse_listing_path).open(encoding="utf-8-sig", newline="") as stream:
        sse_rows = list(csv.DictReader(stream))
    sse_listing = {row["provider_symbol"].split(".")[0]: row for row in sse_rows}
    frozen = []
    for row in records:
        master = roster[row["code"]]
        exchange = master["exchange"]
        expected_code = row["code"]
        listing = resolve_listing(expected_code, exchange, roster, sse_listing)
        if listing["listing_date"] > target:
            raise ValueError(f"listing date after watchlist target: {row['code']}")
        suffix = "SH" if exchange == "SSE" else "SZ"
        name_matches = row["watchlist_name"] == master["fund_name"]
        frozen.append({
            **row,
            "provider_symbol": f"{row['code']}.{suffix}",
            "exchange": exchange,
            "master_name": master["fund_name"],
            "identity_status": "VERIFIED" if name_matches else "VERIFIED_CODE_NAME_DIFFERS",
            "name_matches_master": name_matches,
            **listing,
        })
    codes = [row["code"] for row in frozen]
    if len(set(codes)) != len(codes):
        raise ValueError("duplicate watchlist code after identity mapping")
    return {
        "version": "1.0",
        "dataset": "etf_watchlist_adjusted_price",
        "as_of": target,
        "window_start": _window_start(target),
        "metrics_file": "inputs/metrics.csv",
        "metrics_sha256": digest(metrics_path),
        "master": {
            "roster": "data/reference/etf_universe/20261127/roster.csv",
            "roster_sha256": expected_roster_sha,
            "roster_manifest": "data/reference/etf_universe/20261127/manifest.json",
            "sse_listing": "data/audits/etf_adjusted_backfill/listing_evidence_sse_official.csv",
            "sse_listing_sha256": digest(sse_listing_path),
        },
        "counts": {
            "rows": len(frozen),
            "unique_codes": len(set(codes)),
            "sse": sum(row["exchange"] == "SSE" for row in frozen),
            "szse": sum(row["exchange"] == "SZSE" for row in frozen),
            "name_matches_master": sum(row["name_matches_master"] for row in frozen),
            "original_missing_window": sum(row["original_status"] == WATCHLIST_STATUS for row in frozen),
            "listing_after_window_start": sum(row["listing_date"] > _window_start(target) for row in frozen),
        },
        "records": frozen,
    }


def _window_start(target: str) -> str:
    day = date.fromisoformat(target)
    return date(day.year - 2, day.month,
                min(day.day, calendar.monthrange(day.year - 2, day.month)[1])).isoformat()


def normalize_notice_text(text: str) -> str:
    return re.sub(r"[ \t\u3000]+", " ", text or "")


def compact_text(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def _date_from_groups(groups) -> str:
    return date(*map(int, groups)).isoformat()


def parse_cash_terms(text: str) -> tuple[str, str] | None:
    """Extract the ex-date and per-share cash amount from an issuer notice.

    The parser is intentionally conservative: conflicting or missing terms are
    rejected rather than guessed.  Amounts expressed per 10 units are converted
    to per-unit values with exact decimals.
    """
    normalized = normalize_notice_text(text)
    compact = compact_text(text)
    date_match = re.search(
        r"除息日\s*[:：]?\s*(20\d{2})\s*[年/-]\s*(\d{1,2})\s*[月/-]\s*(\d{1,2})",
        normalized,
    )
    if not date_match:
        date_match = re.search(
            r"除息日\s*[:：]?\s*(20\d{2})(\d{2})(\d{2})", compact
        )
    if not date_match:
        return None
    effective = _date_from_groups(date_match.groups())

    candidates: list[tuple[Decimal, int, str]] = []

    def add(amount_text: str, units: int, source: str):
        amount = Decimal(amount_text)
        if amount <= 0 or units <= 0:
            return
        candidates.append((amount / units, units, source))

    for match in re.finditer(
        r"本次(?:基金)?分红方案\s*[（(][^）)]*?元\s*/\s*(\d+)\s*份"
        r"[^）)]*[）)]\s*([0-9]+(?:\.[0-9]+)?)",
        compact,
    ):
        add(match[2], int(match[1]), "fixed_scheme")
    for match in re.finditer(
        r"本次(?:基金)?分红方案\s*(?:[（(][^）)]{0,40}[）)])?\s*"
        r"([0-9]+(?:\.[0-9]+)?)\s*元\s*/\s*(\d+)\s*份",
        compact,
    ):
        add(match[1], int(match[2]), "fixed_scheme_alt")
    for match in re.finditer(
        r"本次(?:基金)?分红方案\s*[（(]\s*单位\s*[:：]?\s*元\s*/\s*(\d+)\s*份"
        r"(?:基金份额)?\s*[）)]\s*([0-9]+(?:\.[0-9]+)?)",
        compact,
    ):
        add(match[2], int(match[1]), "scheme_with_unit")
    for match in re.finditer(
        r"本次(?:基金)?分红方案\s*[（(]\s*单位\s*[:：]?\s*元\s*/\s*(\d+)\s*份基金份\s*"
        r"([0-9]+(?:\.[0-9]+)?)\s*额\s*[）)]",
        compact,
    ):
        add(match[2], int(match[1]), "scheme_with_unit_wrapped")
    for match in re.finditer(
        r"每\s*(\d+)\s*份(?:基金)?份额(?:派发|分配|分红|派发现金红利)?\s*"
        r"(?:人民币)?\s*([0-9]+(?:\.[0-9]+)?)\s*元",
        compact,
    ):
        add(match[2], int(match[1]), "per_units")
    for match in re.finditer(
        r"每份(?:基金)?份额(?:派发|分配|分红|派发现金红利)?\s*"
        r"(?:人民币)?\s*([0-9]+(?:\.[0-9]+)?)\s*元",
        compact,
    ):
        add(match[1], 1, "per_share")
    for match in re.finditer(
        r"派发现金红利\s*([0-9]+(?:\.[0-9]+)?)\s*元\s*/\s*(\d+)\s*份",
        compact,
    ):
        add(match[1], int(match[2]), "cash_per_units")
    for match in re.finditer(
        r"分红方案\s*(?:[（(][^）)]{0,40}[）)])?\s*"
        r"([0-9]+(?:\.[0-9]+)?)\s*元\s*/\s*(\d+)\s*份",
        compact,
    ):
        add(match[1], int(match[2]), "scheme")

    if not candidates:
        return None
    amounts = {value for value, _, _ in candidates}
    if len(amounts) != 1:
        return None
    amount = next(iter(amounts))
    return effective, str(amount)


def parse_split_terms(text: str) -> tuple[str, str] | None:
    """Extract the split registration date and new/old share ratio."""
    normalized = normalize_notice_text(text)
    compact = compact_text(text)
    date_match = None
    for pattern in (
        r"(?:权益登记日|份额拆分日|拆分日)[^0-9]{0,80}?"
        r"(20\d{2})年(\d{1,2})月(\d{1,2})日",
        r"(?:权益登记日|份额拆分日|拆分日)[^0-9]{0,80}?"
        r"(20\d{2})[-/](\d{1,2})[-/](\d{1,2})",
        r"以(20\d{2})年(\d{1,2})月(\d{1,2})日为[^。]{0,40}权益登记日",
        r"(20\d{2})年(\d{1,2})月(\d{1,2})日[^。]{0,30}进行基金份额拆分",
    ):
        date_match = re.search(pattern, compact)
        if date_match:
            break
    if not date_match and normalized != compact:
        for pattern in (
            r"(?:权益登记日|份额拆分日|拆分日)[^0-9]{0,80}?"
            r"(20\d{2})\s*[年/-]\s*(\d{1,2})\s*[月/-]\s*(\d{1,2})",
            r"以\s*(20\d{2})\s*[年/-]\s*(\d{1,2})\s*[月/-]\s*(\d{1,2})"
            r"\s*为[^。]{0,40}权益登记日",
        ):
            date_match = re.search(pattern, normalized)
            if date_match:
                break
    if not date_match:
        return None
    event_date = _date_from_groups(date_match.groups())

    ratios: list[tuple[Decimal, str]] = []

    def add(value_text: str, source: str):
        value = Decimal(value_text)
        if value > 0 and value != 1:
            ratios.append((value, source))

    for match in re.finditer(
        r"拆分比例为?\s*1\s*[:：]\s*([0-9]+(?:\.[0-9]+)?)", compact
    ):
        add(match[1], "one_to_n")
    for match in re.finditer(
        r"按\s*1\s*[:：]\s*([0-9]+(?:\.[0-9]+)?)\s*的?拆分比例", compact
    ):
        add(match[1], "one_to_n")
    for match in re.finditer(
        r"每\s*1\s*份(?:基金)?份额拆(?:为|成)\s*([0-9]+(?:\.[0-9]+)?)\s*份", compact
    ):
        add(match[1], "per_share")
    for match in re.finditer(
        r"(?:拆分|合并|折算)比例为?\s*([0-9]+(?:\.[0-9]+)?)", compact
    ):
        add(match[1], "bare_ratio")
    for match in re.finditer(
        r"(?:折算|合并)后(?:基金)?份额(?:数|数量)?\s*[=＝]?\s*"
        r"(?:折算|合并)前(?:基金)?份额(?:数|数量)?\s*[×xX*]\s*([0-9]+(?:\.[0-9]+)?)",
        compact,
    ):
        add(match[1], "formula")
    for match in re.finditer(
        r"每\s*([0-9]+(?:\.[0-9]+)?)\s*份(?:基金)?份额折算为\s*1\s*份", compact
    ):
        value = Decimal(match[1])
        if value > 0:
            ratios.append((Decimal(1) / value, "n_to_one"))

    if not ratios:
        return None
    values = {value for value, _ in ratios}
    if len(values) != 1:
        return None
    return event_date, str(next(iter(values)))


def choose_split_effective(raw: Mapping[str, Decimal], sessions: Sequence[str],
                           event_date: str, ratio: Decimal,
                           *, max_candidates: int = 6,
                           tolerance: Decimal = Decimal("0.25")) -> dict | None:
    """Choose the first session after the split registration date whose raw
    price discontinuity is consistent with the official ratio.

    The issuer notice gives the registration/split date, while the exchange
    price series changes on the next session.  The price check prevents a
    holiday or a misparsed date from silently shifting the event.
    """
    later = [day for day in sorted(sessions) if day > event_date]
    best = None
    for effective in later[:max_candidates]:
        index = sessions.index(effective)
        if index == 0:
            continue
        previous = sessions[index - 1]
        if previous not in raw or effective not in raw:
            continue
        observed = raw[previous] / raw[effective]
        score = abs(observed - ratio) / ratio
        if best is None or score < best["score"]:
            best = {"effective": effective, "previous_session": previous,
                    "observed_ratio": str(observed), "score": score}
    if best is None or best["score"] > tolerance:
        return None
    return best


def moving_average(values: Sequence[Decimal], window: int) -> Decimal | None:
    if window <= 0 or len(values) < window:
        return None
    with localcontext() as context:
        context.prec = 38
        return sum(values[-window:], Decimal(0)) / Decimal(window)


def metric_snapshot(dates: Sequence[str], closes: Sequence[Decimal],
                    target: str) -> dict:
    """Compute the requested moving averages and current-price deviations."""
    if len(dates) != len(closes) or not dates:
        raise ValueError("date/close series mismatch")
    ordered = sorted(zip(dates, closes))
    if ordered[-1][0] != target:
        raise ValueError("target close missing from metric series")
    values = [close for _, close in ordered]
    result = {"current_close": str(values[-1]),
              "observations": len(values),
              "first_trade_date": ordered[0][0],
              "last_trade_date": ordered[-1][0]}
    for window in MA_WINDOWS:
        average = moving_average(values, window)
        result[f"ma{window}"] = str(average) if average is not None else None
        result[f"deviation_ma{window}"] = (
            str(values[-1] / average - 1) if average is not None else None
        )
    return result


def classify_original_gap(*, listing_date: str, first_trade_date: str,
                          target: str, observed_sessions: int,
                          expected_sessions: int, missing_sessions: Sequence[str],
                          target_available: bool) -> dict:
    """Explain an original 200-day-window gap without filling prices."""
    if not target_available:
        return {"classification": "TARGET_PRICE_MISSING",
                "explanation": "目标交易日没有可用收盘价"}
    if listing_date > target:
        return {"classification": "LISTING_AFTER_TARGET",
                "explanation": "上市日晚于观察目标日"}
    if observed_sessions >= 200:
        return {"classification": "ORIGINAL_WINDOW_GAP_NOT_REPRODUCED",
                "explanation": "当前候选序列已有至少200个交易日，原缺价不能由上市不足解释"}
    if missing_sessions:
        return {"classification": "PROVIDER_OR_SUSPENSION_GAP",
                "explanation": "上市后仍存在日历内缺失交易日，需独立停牌或供应商证据"}
    if first_trade_date > listing_date:
        return {"classification": "LISTING_EVIDENCE_OR_PROVIDER_START_MISMATCH",
                "explanation": "首个候选交易日晚于已核验上市日"}
    return {"classification": "LISTING_HISTORY_INSUFFICIENT",
            "explanation": f"上市日至目标日仅{observed_sessions}个交易日，不足200日"}


def compare_metric_to_input(ours: Mapping[str, str | None],
                            original: Mapping[str, str]) -> dict:
    """Compare candidate facts with the exported metrics for review only."""
    fields = {
        "current_close": "现价",
        "ma30": "MA30",
        "ma50": "MA50",
        "ma200": "MA200",
        "deviation_ma200": "偏离MA200",
    }
    tolerance = {
        "current_close": Decimal("0.000000001"),
        "ma30": Decimal("0.000000001"),
        "ma50": Decimal("0.000000001"),
        "ma200": Decimal("0.000000001"),
        "deviation_ma200": Decimal("0.000000000001"),
    }
    result = {}
    for ours_key, input_key in fields.items():
        left = _decimal(str(ours.get(ours_key) or ""))
        right = _decimal(original.get(input_key, ""))
        if left is None or right is None:
            result[ours_key] = {"status": "UNAVAILABLE"}
            continue
        delta = left - right
        result[ours_key] = {
            "status": "MATCH" if abs(delta) <= tolerance[ours_key] else "DIFFERS",
            "delta": str(delta),
            "abs_delta": str(abs(delta)),
        }
    return result
