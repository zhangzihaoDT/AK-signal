"""Official disclosure collection and corporate-action identification."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path

from ..io import compact, sha256, write_json
from ..sources.cninfo import cninfo_identity, cninfo_index, fetch_document
from ..sources.http import OfflineSession
from ..sources.sse import sse_index
from .annual_reports import index_coverage_listing_date
from .recognition import fact_from_candidate_without_prices
from .terms import (
    choose_split_effective,
    is_action_candidate,
    parse_cash_terms,
    parse_split_terms,
)


def _day(value: str) -> date:
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError(f"invalid ISO date: {value!r}")
    return parsed


def _relative(path, root: Path):
    if path is None:
        return None
    try:
        return str(Path(path).resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def collect_disclosures(
    symbol: str,
    listing_date: str,
    target: str,
    archive_dir: Path,
    *,
    session,
    offline: bool = False,
    interval: float = 0.1,
    query_buffer_days: int = 90,
):
    """Collect a complete issuer disclosure index and action-candidate PDFs."""
    symbol = symbol.upper()
    code, market = symbol.split(".")
    exchange = {"SH": "SSE", "SZ": "SZSE"}[market]
    archive_dir = Path(archive_dir).resolve()
    archive_dir.mkdir(parents=True, exist_ok=True)
    query_start = (_day(listing_date) - timedelta(days=query_buffer_days)).isoformat()
    ledger_path = archive_dir / "actions/transport.json"
    ledger = json.loads(ledger_path.read_text(encoding="utf-8")) if ledger_path.is_file() else {}
    use_session = session
    if offline:
        use_session = OfflineSession()
    identity_info = None
    if exchange == "SZSE":
        org_id, identity_record, reason = cninfo_identity(
            archive_dir, use_session, ledger, code, interval
        )
        if reason or not org_id:
            raise ValueError(f"{symbol}: CNINFO identity failed: {reason}")
        identity_info = {
            "org_id": org_id,
            "request": identity_record.get("request"),
            "response": identity_record.get("response"),
            "sha256": identity_record.get("sha256"),
            "status": identity_record.get("status"),
        }
        announcements, pages, reason = cninfo_index(
            archive_dir, use_session, ledger, code, org_id,
            query_start, target, interval,
        )
        source = "cninfo_identity_bound_fund_disclosure"
    else:
        announcements, pages, reason = sse_index(
            archive_dir, use_session, ledger, code, query_start, target, interval
        )
        source = "sse_fund_disclosure"
    if reason:
        raise ValueError(f"{symbol}: disclosure index failed: {reason}")
    page_records = [{
        "request": item["request"],
        "response": item["record"].get("response"),
        "sha256": item["record"].get("sha256"),
        "status": item["record"].get("status"),
    } for item in pages]
    candidates = []
    for hit in announcements:
        if not is_action_candidate(hit["title"], hit.get("source_kind")):
            continue
        candidate = fetch_document(archive_dir, use_session, ledger, symbol, hit, interval)
        if candidate.get("document"):
            candidate["document_abs"] = candidate["document"]
            candidate["document"] = _relative(candidate["document"], archive_dir)
        if candidate.get("text_path"):
            candidate["text_path_abs"] = candidate["text_path"]
            candidate["text_path"] = _relative(candidate["text_path"], archive_dir)
        candidates.append(candidate)
    write_json(ledger_path, ledger)
    result = {
        "symbol": symbol,
        "code": code,
        "exchange": exchange,
        "listing_date": listing_date,
        "identity": identity_info,
        "coverage_start": listing_date,
        "index_query_start": query_start,
        "coverage_end": target,
        "source": source,
        "complete": True,
        "reasons": [],
        "pages": page_records,
        "announcements": announcements,
        "candidates": candidates,
        "archive_dir": str(archive_dir),
    }
    write_json(archive_dir / "index.json", result)
    return result


def identify_corporate_actions(
    index: dict,
    archive_dir: Path,
    sessions: list[str],
    raw: dict[str, Decimal],
    symbol: str,
):
    """Turn official announcement candidates into verified event facts."""
    archive_dir = Path(archive_dir)
    coverage_start = index["coverage_start"]
    coverage_end = index["coverage_end"]
    facts = []
    reviews = []
    unresolved = []
    for candidate in index.get("candidates", []):
        text_path = Path(candidate.get("text_path") or "")
        if not text_path.is_absolute():
            text_path = archive_dir / text_path
        if not text_path.is_file():
            unresolved.append(f"ACTION_TEXT_MISSING:{candidate.get('url')}")
            continue
        text = text_path.read_text(encoding="utf-8")
        hit = {
            **candidate,
            "document": candidate.get("document"),
            "text_path": candidate.get("text_path"),
        }
        fact, reason = fact_from_candidate_without_prices(symbol, hit, text, sessions)
        if fact is None:
            if ("分红方式变更规则" in compact(text)
                    and parse_cash_terms(text) is None
                    and parse_split_terms(text) is None):
                reviews.append({
                    "id": candidate.get("id"),
                    "title": candidate.get("title"),
                    "date": candidate.get("date"),
                    "url": candidate.get("url"),
                    "document": candidate.get("document"),
                    "document_sha256": candidate.get("sha256"),
                    "text_file": candidate.get("text_path"),
                    "text_sha256": candidate.get("text_sha256"),
                    "disposition": "NON_ACTION_MANAGER_POLICY_RULE_CHANGE",
                    "basis": "基金分红方式变更规则调整，非具体基金收益分配或拆分、折算事件",
                })
                continue
            unresolved.append(f"ACTION_UNRESOLVED:{reason}:{candidate.get('url')}")
            reviews.append({
                "id": candidate.get("id"),
                "title": candidate.get("title"),
                "url": candidate.get("url"),
                "disposition": "UNRESOLVED",
                "reason": reason,
            })
            continue
        if fact["kind"] == "split":
            chosen = choose_split_effective(
                raw, sessions, fact["source_event_date"],
                Decimal(fact["new_to_old_ratio"]),
            )
            if chosen is None:
                unresolved.append(f"SPLIT_EFFECTIVE_UNVERIFIED:{candidate.get('url')}")
                reviews.append({
                    "id": candidate.get("id"),
                    "title": candidate.get("title"),
                    "url": candidate.get("url"),
                    "disposition": "UNRESOLVED",
                    "reason": "SPLIT_EFFECTIVE_SESSION_UNVERIFIED",
                })
                continue
            fact["effective_date"] = chosen["effective"]
            fact["observed_pre_event_ratio"] = chosen["observed_ratio"]
            fact["ratio_check"] = "PRICE_DISCONTINUITY_CONSISTENT"
        if fact["kind"] == "cash":
            if fact["effective_date"] not in sessions or fact["effective_date"] not in raw:
                unresolved.append(f"CASH_EFFECTIVE_MISSING:{candidate.get('url')}")
                continue
            prior = [day for day in sessions if day < fact["effective_date"]]
            if not prior or prior[-1] not in raw:
                unresolved.append(f"CASH_PREVIOUS_SESSION_MISSING:{candidate.get('url')}")
                continue
            fact["previous_session"] = prior[-1]
        if fact["kind"] == "split":
            prior = [day for day in sessions if day < fact["effective_date"]]
            if not prior or prior[-1] not in raw:
                unresolved.append(f"SPLIT_PREVIOUS_SESSION_MISSING:{candidate.get('url')}")
                continue
            fact["previous_session"] = prior[-1]
        if not coverage_start < fact["effective_date"] <= coverage_end:
            disposition = "OUTSIDE_EFFECTIVE_WINDOW"
        else:
            disposition = "CONFIRMED_EVENT"
            facts.append(fact)
        reviews.append({
            "id": candidate.get("id"),
            "title": candidate.get("title"),
            "date": candidate.get("date"),
            "url": candidate.get("url"),
            "document": candidate.get("document"),
            "document_sha256": candidate.get("sha256"),
            "text_file": candidate.get("text_path"),
            "text_sha256": candidate.get("text_sha256"),
            "disposition": disposition,
            "impact": "PRICE_ADJUSTMENT_REQUIRED" if disposition == "CONFIRMED_EVENT" else "NONE_IN_EFFECTIVE_WINDOW",
        })
    deduped = {}
    for fact in facts:
        key = (fact["kind"], fact["effective_date"])
        if key in deduped:
            existing = deduped[key]
            same = (
                existing.get("cash_per_share") == fact.get("cash_per_share")
                and existing.get("new_to_old_ratio") == fact.get("new_to_old_ratio")
            )
            if not same:
                unresolved.append(f"CONFLICTING_ACTION_TERMS:{fact['effective_date']}")
            continue
        deduped[key] = fact
    facts = sorted(deduped.values(), key=lambda item: (item["effective_date"], item["kind"]))
    for fact in facts:
        fact.update(
            coverage_start=coverage_start,
            coverage_end=coverage_end,
            history_complete=not unresolved and index.get("complete") is True,
            applicable=True,
        )
    if unresolved or not index.get("complete"):
        status = "HISTORY_INCOMPLETE" if not index.get("complete") else "ACTION_UNRESOLVED"
        history_complete = False
    elif facts:
        status = "CONFIRMED_ACTION"
        history_complete = True
    else:
        status = "CONFIRMED_NO_ACTION"
        history_complete = True
    coverage = {
        "symbol": index["symbol"],
        "code": index["code"],
        "exchange": index["exchange"],
        "listing_date": index_coverage_listing_date(index),
        "coverage_start": coverage_start,
        "coverage_end": coverage_end,
        "source": index.get("source"),
        "history_complete": history_complete,
        "status": status,
        "event_count": len(facts),
        "applicable_event_count": len(facts),
        "unresolved": unresolved,
        "reasons": list(index.get("reasons", [])) + unresolved,
        "events": [{
            "kind": fact["kind"],
            "effective_date": fact["effective_date"],
            "cash_per_share": fact.get("cash_per_share"),
            "new_to_old_ratio": fact.get("new_to_old_ratio"),
        } for fact in facts],
    }
    return facts, coverage, reviews, unresolved


__all__ = ["collect_disclosures", "identify_corporate_actions"]
