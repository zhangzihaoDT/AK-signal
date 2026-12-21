"""Watchlist-specific frozen archive verification (research/validation layer).

Reusable Tencent, disclosure, corporate-action and adjustment primitives live
in ``src.market_facts.etf_adjusted``. This module only retains the frozen
watchlist cohort archive semantics used by the research daily updater and the
historical validation script.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path

from src.market_facts.etf_adjusted import (
    DisclosureArchive,
    checked_archive,
    cninfo_identity,
    cninfo_index,
    decode_tencent,
    fact_from_candidate_without_prices,
    is_action_candidate,
    matches_joint_notice,
    read_json,
    replay_pdf_text,
    sha256,
    sse_index,
    suspension_fact,
    suspension_status,
    tx_symbol,
    verify_file,
    write_json,
)
from src.common.watchlist_runtime import PATHS

ROOT = PATHS.delivery

WATCHLIST_ARCHIVE = ROOT / "data/audits/etf_watchlist_price_store/v1.0/20261127-750k"
V01 = ROOT / "data/audits/etf_corporate_actions/v0.1/20261130"
V10 = ROOT / "data/sources/etf_adjusted/v1.0/20261130"


EVENTS_SHA256 = "47681e4cfac7f7e140b6cf4988764163dae2336f7e78057bd16bf7a73a27293c"


def check_events():
    checked_archive(V01, "events.json", EVENTS_SHA256)


def archive_contract(out: Path) -> dict:
    path = Path(out) / "archive_contract.json"
    return read_json(path) if path.exists() else {}


def load_watchlist(out: Path) -> dict:
    out = Path(out)
    contract = archive_contract(out)
    manifest_path = checked_archive(
        out, "watchlist_manifest.json",
        contract.get(
            "watchlist_manifest_sha256",
            "978cca2b3e12bba4c25fea8eea117f4f1e7f9d66ac54f779d2b0691a06de5e07",
        ),
    )
    manifest = read_json(manifest_path)
    csv_path = out / manifest["metrics_file"]
    verify_file(csv_path, manifest["metrics_sha256"])
    records = manifest["records"]
    expected_count = contract.get("watchlist_count", 258)
    if (len(records) != expected_count or len({row["code"] for row in records}) != expected_count
            or any(row["identity_status"] != "VERIFIED" for row in records)):
        raise ValueError("frozen watchlist denominator changed")
    return manifest


def prepared(out: Path) -> dict:
    return load_watchlist(out)


def reused_event_index() -> tuple[dict, dict[str, dict]]:
    """Load and verify V0.1 event facts for the overlap watchlist symbols."""
    events = read_json(V01 / "events.json")
    by_url = {}
    for event in events:
        document = Path(event["document"])
        if not document.exists():
            continue
        verify_file(document, event["sha256"])
        text = None
        for candidate in (document.with_suffix(".bin.txt"),
                          document.with_suffix(".pdf.txt"),
                          Path(str(document) + ".txt")):
            if candidate.exists():
                text = candidate
                break
        by_url[event["url"]] = {**event, "document": str(document),
                                "text_path": str(text) if text else None,
                                "text_sha256": sha256(text) if text else None,
                                "reused": True}
    return {event["symbol"]: event for event in events}, by_url


def build_action_store(out: Path, target: str, *, verified_indexes=None,
                       dispositions=None) -> tuple[list[dict], list[dict]]:
    out = Path(out)
    manifest = load_watchlist(out)
    with (V10 / "sessions.csv").open(newline="") as stream:
        import csv
        sessions = [row["trade_date"] for row in csv.DictReader(stream)]
    sessions = [day for day in sessions if day <= target]
    _, reused_by_url = reused_event_index()
    events = []
    coverage = []
    for row in manifest["records"]:
        symbol = row["provider_symbol"]
        path = out / "actions/indexes" / f"{symbol}.json"
        if verified_indexes is None and not path.exists():
            coverage.append({
                "symbol": symbol, "code": row["code"], "name": row["master_name"],
                "status": "HISTORY_INCOMPLETE", "history_complete": False,
                "reasons": ["ACTION_INDEX_NOT_COLLECTED"], "events": [],
            })
            continue
        index = read_json(path) if verified_indexes is None else verified_indexes[symbol]
        start = index["coverage_start"]
        end = index["coverage_end"]
        facts = []
        unresolved = list(index.get("reasons", []))
        for reused in reused_by_url.values():
            if reused["symbol"] != symbol or reused["effective_date"] > end:
                continue
            facts.append({
                "symbol": symbol, "kind": reused["kind"],
                "announcement_date": reused.get("announcement_date"),
                "effective_date": reused["effective_date"],
                "source_event_date": reused.get("source_event_date", reused["effective_date"]),
                "cash_per_share": reused.get("cash_per_share"),
                "new_to_old_ratio": reused.get("new_to_old_ratio"),
                "source": reused.get("source"),
                "title": reused.get("title", ""),
                "url": reused["url"], "document": reused["document"],
                "sha256": reused["sha256"],
                "text_sha256": reused.get("text_sha256"),
                "joint_order": reused.get("joint_order"),
                "cash_unit": reused.get("cash_unit"),
                "reused": True,
            })
        for hit in index.get("announcements", []):
            if not is_action_candidate(hit["title"], hit.get("source_kind")):
                continue
            reused = reused_by_url.get(hit["url"])
            if reused:
                fact = {"symbol": symbol, "kind": reused["kind"],
                        "announcement_date": reused.get("announcement_date"),
                        "effective_date": reused["effective_date"],
                        "source_event_date": reused.get("source_event_date", reused["effective_date"]),
                        "cash_per_share": reused.get("cash_per_share"),
                        "new_to_old_ratio": reused.get("new_to_old_ratio"),
                        "source": reused.get("source"),
                        "title": reused.get("title", hit["title"]),
                        "url": hit["url"], "document": reused["document"],
                        "sha256": reused["sha256"],
                        "text_sha256": reused.get("text_sha256"),
                        "joint_order": reused.get("joint_order"),
                        "cash_unit": reused.get("cash_unit"),
                        "reused": True}
                facts.append(fact)
                continue
            candidate = next((item for item in index.get("candidates", [])
                              if item.get("id") == hit.get("id")), None)
            if candidate is None or not candidate.get("text_path"):
                unresolved.append("ACTION_DOCUMENT_OR_TEXT_UNAVAILABLE")
                continue
            text_path = Path(candidate["text_path"])
            if not text_path.exists():
                unresolved.append("ACTION_TEXT_MISSING")
                continue
            text = text_path.read_text(encoding="utf-8")
            fact, reason = fact_from_candidate_without_prices(symbol, candidate, text, sessions)
            if reason:
                unresolved.append(reason)
            else:
                facts.append(fact)
        if dispositions is not None:
            first_terms = {}
            for fact in facts:
                key = (fact["kind"], fact["effective_date"])
                terms = (fact.get("cash_per_share"), fact.get("new_to_old_ratio"),
                         fact.get("joint_order"), fact.get("cash_unit"))
                prior = first_terms.setdefault(key, (fact["url"], terms))
                status = "CONFIRMED_EVENT" if start < fact["effective_date"] <= end else "OUTSIDE_EFFECTIVE_WINDOW"
                if prior[0] != fact["url"]:
                    status = "DUPLICATE" if prior[1] == terms else "UNRESOLVED"
                dispositions[(symbol, fact["url"])] = status
            for candidate in index["candidates"]:
                dispositions.setdefault((symbol, candidate["url"]), "UNRESOLVED")
        deduped = {}
        for fact in facts:
            key = (fact["kind"], fact["effective_date"])
            if key in deduped:
                existing = deduped[key]
                same = (existing.get("cash_per_share") == fact.get("cash_per_share")
                        and existing.get("new_to_old_ratio") == fact.get("new_to_old_ratio"))
                if not same:
                    unresolved.append("CONFLICTING_ACTION_TERMS")
                continue
            deduped[key] = fact
        facts = list(deduped.values())
        if unresolved:
            status = "HISTORY_INCOMPLETE" if not index.get("complete") else "ACTION_UNRESOLVED"
        elif facts:
            status = "CONFIRMED_ACTION"
        elif index.get("complete"):
            status = "CONFIRMED_NO_ACTION"
        else:
            status = "HISTORY_INCOMPLETE"
        for fact in facts:
            fact.update(coverage_start=start, coverage_end=end,
                        history_complete=not unresolved and index.get("complete", False))
            fact["applicable"] = start < fact["effective_date"] <= end
            events.append(fact)
        coverage.append({
            "symbol": symbol,
            "code": row["code"],
            "name": row["master_name"],
            "exchange": row["exchange"],
            "listing_date": row["listing_date"],
            "coverage_start": start,
            "coverage_end": end,
            "source": index.get("source"),
            "history_complete": not unresolved and index.get("complete", False),
            "status": status,
            "event_count": len(facts),
            "applicable_event_count": sum(start < fact["effective_date"] <= end for fact in facts),
            "unresolved": unresolved,
            "reasons": list(index.get("reasons", [])) + unresolved,
            "events": [{"kind": fact["kind"], "effective_date": fact["effective_date"],
                        "cash_per_share": fact.get("cash_per_share"),
                        "new_to_old_ratio": fact.get("new_to_old_ratio")}
                       for fact in facts],
        })
    if verified_indexes is None:
        write_json(out / "actions/events.json", events)
        write_json(out / "actions/coverage.json", coverage)
    return events, coverage


def load_suspension_evidence(out, indexes, price_ledger, start, target):
    from src.market_facts.etf_adjusted import checked_archive

    out = Path(out)
    directory = out / "actions/suspensions"
    archive_manifest = checked_archive(
        directory, "manifest.json",
        archive_contract(out).get(
            "suspension_manifest_sha256",
            "355e84e5d8c2cf41065387fb4a3edd980a23580a63f431efa5861f241e283224",
        ),
    )
    rows = read_json(archive_manifest)
    records = {}
    paths = []
    for row in rows:
        symbol, url = row["symbol"], row["url"]
        key = (symbol, url)
        notices = {item["url"]: item for item in indexes[symbol]["announcements"]}
        if url not in notices or key in records:
            raise ValueError(f"unbound or duplicate suspension evidence: {key}")
        paths.append(checked_archive(directory, row["file"], row["sha256"]))
        text_path = checked_archive(directory, row["text_file"], row["text_sha256"])
        records[key] = (row, notices[url], text_path.read_text(encoding="utf-8").strip())
    for record, text in zip(records.values(), replay_pdf_text(paths), strict=True):
        if not text or text != record[2]:
            raise ValueError(f"suspension text differs from original: {record[0]['url']}")
    evidence = defaultdict(list)
    for (symbol, url), (row, notice, text) in records.items():
        prior = records.get((symbol, row.get("corroborating_url")))
        if row.get("corroborating_url") and not prior:
            raise ValueError(f"missing prior suspension evidence: {url}")
        fact = suspension_fact(
            text, symbol.split(".")[0],
            corroborating_text=prior[2] if prior else None,
            corroborating_date=prior[1].get("date") if prior else None,
            announcement_date=notice.get("date"),
        )
        if fact is None:
            continue
        day = fact["suspension_date"]
        if not start <= day <= target:
            continue
        supported = []
        for mode in ("raw", "qfq"):
            saved = price_ledger[f"{symbol}.{mode}"][-1]
            capture = checked_archive(out, saved["response"], saved["sha256"])
            fields = decode_tencent(capture.read_text(), tx_symbol(symbol))
            if any(bar[0] == day and Decimal(str(bar[5])) > 0
                   for bars in fields.values() for bar in bars):
                supported.append({"mode": mode, "sha256": saved["sha256"]})
        fact.update({
            "url": url, "announcement_date": notice["date"],
            "document_sha256": row["sha256"], "text_sha256": row["text_sha256"],
            "evidence_document": row["file"],
            "evidence_source_url": url,
            "corroborating_url": row.get("corroborating_url"),
            "corroborating_document": prior[0]["file"] if prior else None,
            "corroborating_document_sha256": prior[0]["sha256"] if prior else None,
            "status": suspension_status(fact, {day} if supported else set()),
            "conflict": supported,
        })
        evidence[symbol].append(fact)
    return dict(evidence)


def disclosure_window(record, watchlist, target):
    start = max(date.fromisoformat(record["listing_date"]),
                date.fromisoformat(watchlist["window_start"]))
    if watchlist["as_of"] != target or start > date.fromisoformat(target):
        raise ValueError("watchlist listing, price window or anchor mismatch")
    return start.isoformat(), (start - timedelta(days=90)).isoformat()


def require_ledger_match(saved_events, saved_coverage, events, coverage):
    if saved_events != events:
        raise ValueError("corporate action event ledger differs from archived evidence")
    if saved_coverage != coverage or any(not row["history_complete"] for row in coverage):
        raise ValueError("corporate action coverage differs from archived evidence or is incomplete")


def verify_action_evidence(out: Path, watchlist: dict, target: str):
    out = Path(out)
    transport = checked_archive(
        out, "actions/transport.json",
        archive_contract(out).get(
            "action_transport_sha256",
            "355c4a1fa43b54a7b97f5c1afdcc073ddde561dcfccd4adb39c9048b39cc759a",
        ),
    )
    archive = DisclosureArchive(out, read_json(transport), workspace=ROOT)
    check_events()
    _, reused_by_url = reused_event_index()
    indexes = {}
    text_captures = {}
    for row in watchlist["records"]:
        symbol, code = row["provider_symbol"], row["code"]
        try:
            index = read_json(out / "actions/indexes" / f"{symbol}.json")
            start, query_start = disclosure_window(row, watchlist, target)
            args = (out, None, {}, code)
            if row["exchange"] == "SZSE":
                org, identity, reason = cninfo_identity(*args, 0, fetch=archive.fetch)
                if reason or index["identity"] != {
                    "org_id": org, "response": identity["response"], "sha256": identity["sha256"],
                }:
                    raise ValueError("official disclosure identity mismatch")
                notices, pages, reason = cninfo_index(
                    *args, org, query_start, target, 0, fetch=archive.fetch)
                source = "cninfo_identity_bound_fund_disclosure"
            else:
                notices, pages, reason = sse_index(
                    *args, query_start, target, 0, fetch=archive.fetch)
                source = "sse_fund_disclosure"
            expected = {
                "symbol": symbol, "code": code, "exchange": row["exchange"],
                "coverage_start": start, "index_query_start": query_start,
                "coverage_end": target, "source": source, "complete": True,
                "announcements": notices, "reasons": [],
                "pages": [{"request": page["request"], **{
                    key: page["record"][key] for key in ("response", "sha256", "status")
                }} for page in pages],
            }
            if (reason or any(index.get(key) != value for key, value in expected.items())
                    or any(not query_start <= notice["date"] <= target for notice in notices)):
                raise ValueError("official disclosure index, pagination or window mismatch")
            hits = [notice for notice in notices
                    if is_action_candidate(notice["title"], notice["source_kind"])]
            candidates = index["candidates"]
            if len(hits) != len(candidates):
                raise ValueError("official disclosure candidate count mismatch")
            for hit, candidate in zip(hits, candidates):
                if any(candidate.get(key) != value for key, value in hit.items()):
                    raise ValueError("official disclosure candidate identity mismatch")
                reused = reused_by_url.get(hit["url"])
                archive.check_document(candidate, reused)
                if reused is None:
                    text_captures[Path(candidate["document"])] = Path(candidate["text_path"])
                elif reused["symbol"] != symbol:
                    raise ValueError("reused event is for a different ETF")
            indexes[symbol] = index
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"{symbol}: corporate action evidence failed: {exc}") from exc
    for (document, text_path), text in zip(
        text_captures.items(), replay_pdf_text(text_captures), strict=True
    ):
        if not text or text != text_path.read_text(encoding="utf-8").strip():
            raise ValueError(f"announcement text differs from original: {document.name}")
    dispositions = {}
    events, coverage = build_action_store(
        out, target, verified_indexes=indexes, dispositions=dispositions)
    require_ledger_match(read_json(out / "actions/events.json"),
                         read_json(out / "actions/coverage.json"), events, coverage)
    for (symbol, url), status in tuple(dispositions.items()):
        if status != "UNRESOLVED":
            continue
        candidate = next(hit for hit in indexes[symbol]["candidates"] if hit["url"] == url)
        text = Path(candidate["text_path"]).read_text(encoding="utf-8")
        if matches_joint_notice(text, symbol, events):
            dispositions[(symbol, url)] = "DUPLICATE"
        else:
            raise ValueError(f"{symbol}: unresolved official disclosure candidate: {url}")
    return events, {row["symbol"]: row for row in coverage}, indexes, dispositions


__all__ = [
    "V01",
    "V10",
    "WATCHLIST_ARCHIVE",
    "archive_contract",
    "build_action_store",
    "disclosure_window",
    "load_suspension_evidence",
    "load_watchlist",
    "prepared",
    "require_ledger_match",
    "reused_event_index",
    "verify_action_evidence",
]
