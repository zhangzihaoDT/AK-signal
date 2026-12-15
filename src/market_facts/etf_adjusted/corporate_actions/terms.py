"""Issuer corporate-action notice rules and exact term parsers."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
import re
from typing import Mapping, Sequence

ACTION_TITLE = re.compile(r"分红|收益分配|份额.{0,2}(?:折算|拆分|分拆|合并)")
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
        r"本次(?:基金)?分红方案\s*[（(]\s*单位\s*[:：]?\s*元\s*\/\s*(\d+)\s*份"
        r"(?:基金份额)?\s*[）)]\s*([0-9]+(?:\.[0-9]+)?)",
        compact,
    ):
        add(match[2], int(match[1]), "scheme_with_unit")
    for match in re.finditer(
        r"本次(?:基金)?分红方案\s*[（(]\s*单位\s*[:：]?\s*元\s*\/\s*(\d+)\s*份基金份\s*"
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


__all__ = [
    "ACTION_TITLE",
    "POLICY_TITLE",
    "choose_split_effective",
    "compact_text",
    "is_action_candidate",
    "normalize_notice_text",
    "parse_cash_terms",
    "parse_split_terms",
]
