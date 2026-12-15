"""Recognition of verified corporate-action facts and application to actions."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
import re

from ..adjustment import Action
from .terms import choose_split_effective, parse_cash_terms, parse_split_terms


def announcement_date(hit: dict) -> str | None:
    if hit.get("date"):
        return hit["date"]
    match = re.search(r"/(20\d\d-\d\d-\d\d)/", hit.get("url", ""))
    return match[1] if match else None


def fact_from_candidate(symbol: str, hit: dict, text: str,
                        sessions: list[str], raw: dict[str, Decimal]) -> tuple[dict | None, str | None]:
    title = hit.get("title", "")
    compact_title = re.sub(r"\s+", "", title)
    is_split = bool(re.search(r"份额.{0,2}(?:折算|拆分|分拆|合并)", compact_title))
    is_cash = bool(re.search(r"分红|收益分配|利润分配", compact_title))
    fact = None
    if is_split:
        terms = parse_split_terms(text)
        if terms is None:
            return None, "SPLIT_TERMS_UNPARSED"
        event_date, ratio_text = terms
        ratio = Decimal(ratio_text)
        chosen = choose_split_effective(raw, sessions, event_date, ratio)
        if chosen is None:
            return None, "SPLIT_EFFECTIVE_SESSION_UNVERIFIED"
        fact = {
            "symbol": symbol, "kind": "split",
            "announcement_date": announcement_date(hit),
            "effective_date": chosen["effective"],
            "source_event_date": event_date,
            "new_to_old_ratio": ratio_text, "cash_per_share": None,
            "source": "fund_manager_official_disclosure",
            "title": title, "url": hit["url"], "document": hit.get("document"),
            "sha256": hit.get("sha256"), "text_sha256": hit.get("text_sha256"),
            "observed_pre_event_ratio": chosen["observed_ratio"],
            "ratio_check": "PRICE_DISCONTINUITY_CONSISTENT",
        }
    if is_cash:
        terms = parse_cash_terms(text)
        if terms is None:
            return None, "CASH_TERMS_UNPARSED"
        effective, amount = terms
        if effective not in sessions:
            return None, "CASH_EX_DATE_NOT_A_SESSION"
        fact = {
            "symbol": symbol, "kind": "cash",
            "announcement_date": announcement_date(hit),
            "effective_date": effective, "source_event_date": effective,
            "cash_per_share": amount, "new_to_old_ratio": None,
            "source": "fund_manager_official_disclosure",
            "title": title, "url": hit["url"], "document": hit.get("document"),
            "sha256": hit.get("sha256"), "text_sha256": hit.get("text_sha256"),
        }
    if fact is None:
        return None, "ACTION_KIND_NOT_RECOGNIZED"
    if fact["effective_date"] not in raw:
        return None, "EVENT_EFFECTIVE_CLOSE_MISSING"
    return fact, None


def fact_from_candidate_without_prices(symbol: str, hit: dict, text: str,
                                       sessions: list[str]) -> tuple[dict | None, str | None]:
    """Parse terms during action-store assembly; split effective date is chosen
    with the raw price series later in the build step."""
    title = hit.get("title", "")
    compact_title = re.sub(r"\s+", "", title)
    is_split = bool(re.search(r"份额.{0,2}(?:折算|拆分|分拆|合并)", compact_title))
    is_cash = bool(re.search(r"分红|收益分配|利润分配", compact_title))
    fact = None
    if is_split:
        terms = parse_split_terms(text)
        if terms is None:
            return None, "SPLIT_TERMS_UNPARSED"
        event_date, ratio_text = terms
        later = [day for day in sessions if day > event_date]
        if not later:
            return None, "SPLIT_EFFECTIVE_SESSION_UNVERIFIED"
        fact = {
            "symbol": symbol, "kind": "split",
            "announcement_date": announcement_date(hit),
            "effective_date": later[0],
            "source_event_date": event_date,
            "new_to_old_ratio": ratio_text, "cash_per_share": None,
            "source": "fund_manager_official_disclosure",
            "title": title, "url": hit["url"], "document": hit.get("document"),
            "sha256": hit.get("sha256"), "text_sha256": hit.get("text_sha256"),
            "effective_date_status": "PENDING_PRICE_DISCONTINUITY_CHECK",
        }
    if is_cash:
        terms = parse_cash_terms(text)
        if terms is None:
            return None, "CASH_TERMS_UNPARSED"
        effective, amount = terms
        fact = {
            "symbol": symbol, "kind": "cash",
            "announcement_date": announcement_date(hit),
            "effective_date": effective, "source_event_date": effective,
            "cash_per_share": amount, "new_to_old_ratio": None,
            "source": "fund_manager_official_disclosure",
            "title": title, "url": hit["url"], "document": hit.get("document"),
            "sha256": hit.get("sha256"), "text_sha256": hit.get("text_sha256"),
            "effective_date_status": "OFFICIAL_EX_DATE",
        }
    if fact is None:
        return None, "ACTION_KIND_NOT_RECOGNIZED"
    return fact, None


def matches_joint_notice(text, symbol, events):
    cash = parse_cash_terms(text)
    split = parse_split_terms(text)
    if not cash or not split:
        return False
    compact = re.sub(r"\s+", "", text)
    if "本次分红方案对应的基金份额为在权益登记日实施拆分业务后的基金份额" not in compact:
        return False
    date_match = re.search(r"除权日[:：]?(20\d{2})年(\d{1,2})月(\d{1,2})日", compact)
    if not date_match or date(*map(int, date_match.groups())).isoformat() != cash[0]:
        return False
    joint = {event["kind"]: event for event in events
             if event["symbol"] == symbol and event["effective_date"] == cash[0]
             and event.get("joint_order") == ["split", "cash"]}
    return (set(joint) == {"cash", "split"}
            and joint["cash"]["cash_unit"] == "post_split_share"
            and Decimal(joint["cash"]["cash_per_share"]) == Decimal(cash[1])
            and Decimal(joint["split"]["new_to_old_ratio"]) == Decimal(split[1])
            and split[0] < cash[0])


def action_facts_for(symbol: str, events: list[dict], sessions: list[str],
                     raw: dict[str, Decimal]) -> tuple[list[Action], dict, list[str]]:
    facts = [event for event in events if event["symbol"] == symbol]
    actions = []
    joint = {}
    reasons = []
    for fact in facts:
        if fact.get("effective_date_status") == "PENDING_PRICE_DISCONTINUITY_CHECK":
            chosen = choose_split_effective(
                raw, sessions, fact["source_event_date"],
                Decimal(fact["new_to_old_ratio"]))
            if chosen is None:
                reasons.append("SPLIT_EFFECTIVE_SESSION_UNVERIFIED")
                continue
            fact = {**fact, "effective_date": chosen["effective"],
                    "observed_pre_event_ratio": chosen["observed_ratio"]}
        effective = fact["effective_date"]
        if effective not in sessions:
            reasons.append("EVENT_NOT_IN_TRADING_CALENDAR")
            continue
        if effective not in raw:
            reasons.append("EVENT_EFFECTIVE_CLOSE_MISSING")
            continue
        previous = sessions[sessions.index(effective) - 1]
        amount = fact.get("cash_per_share") or fact.get("new_to_old_ratio")
        if amount is None:
            reasons.append("ACTION_TERMS_MISSING")
            continue
        actions.append(Action(effective, previous, fact["kind"], Decimal(amount)))
        if fact.get("joint_order"):
            joint[effective] = tuple(fact["joint_order"])
    if any(sum(1 for action in actions if action.effective == day) > 1
           for day in {action.effective for action in actions}):
        for day in {action.effective for action in actions}:
            kinds = {action.kind for action in actions if action.effective == day}
            if len(kinds) > 1 and day not in joint:
                reasons.append("SAME_DAY_ACTION_ORDER_UNVERIFIED")
    return actions, joint, reasons


__all__ = [
    "action_facts_for",
    "announcement_date",
    "fact_from_candidate",
    "fact_from_candidate_without_prices",
    "matches_joint_notice",
]
