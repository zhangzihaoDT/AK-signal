"""On-demand ETF full-history collection, rebuild and isolated asset acceptance.

The lifecycle layer owns the adjusted-price asset production contract. It does
not invoke Financial Operators (including Risk Profile) and never switches the
published ``latest`` pointer.
"""
from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
import re

import requests

from ..adjustment import Action, adjust_affine, decimal_value
from ..corporate_actions.annual_reports import verify_annual_reports
from ..corporate_actions.disclosures import (
    collect_disclosures,
    identify_corporate_actions,
)
from ..identity import (
    AUDIT_ROOT,
    CANDIDATE_ROOT,
    resolve_identity,
    WATCHLIST_STATE,
)
from ..io import ROOT, read_json, sha256, write_csv, write_json
from ..readers import read_watchlist_adjusted_batch
from ..sources.http import OfflineSession
from ..sources.tencent import collect_tencent_history, scan_adjustment_differences
from .acceptance import regression_against_latest


def _output_paths(root: Path, code: str, target: str, archive_dir=None, candidate_dir=None):
    stamp = target.replace("-", "")
    audit = Path(archive_dir) if archive_dir else root / AUDIT_ROOT / code / stamp
    candidate = Path(candidate_dir) if candidate_dir else root / CANDIDATE_ROOT / stamp / code
    if not audit.is_absolute():
        audit = root / audit
    if not candidate.is_absolute():
        candidate = root / candidate
    return audit, candidate


def _parse_overrides(values):
    result = {}
    for value in values or []:
        if "=" not in value:
            raise ValueError("annual report override must be YEAR=URL")
        year, url = value.split("=", 1)
        if not re.fullmatch(r"20\d{2}", year) or not url.startswith("https://"):
            raise ValueError("annual report override must be YEAR=https://URL")
        result[year] = url
    return result


def _load_csv_rows(path: Path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _sessions(asset_dir: Path, target: str):
    rows = _load_csv_rows(asset_dir / "sessions.csv")
    sessions = [row["trade_date"] for row in rows if row["trade_date"] <= target]
    if not sessions or sessions[-1] != target:
        raise ValueError("latest asset trading calendar does not cover target date")
    return sessions


def run_backfill(
    code,
    *,
    target: str | None = None,
    root: Path = ROOT,
    archive_dir: Path | None = None,
    candidate_dir: Path | None = None,
    offline: bool = False,
    session=None,
    interval: float = 0.1,
    annual_report_overrides: dict[str, str] | None = None,
    annual_report_override_values: list[str] | None = None,
):
    """Collect evidence, rebuild adjusted history and accept one isolated ETF candidate."""
    root = Path(root).resolve()
    identity = resolve_identity(code, root)
    target = target or identity["target"]
    if target > identity["target"]:
        raise ValueError("target exceeds latest published calendar date")
    if date.fromisoformat(identity["listing_date"]) > date.fromisoformat(target):
        raise ValueError("listing date is after target")
    audit_dir, candidate_dir = _output_paths(root, identity["symbol"], target, archive_dir, candidate_dir)
    audit_dir.mkdir(parents=True, exist_ok=True)
    candidate_dir.mkdir(parents=True, exist_ok=True)
    asset_dir = identity["asset_dir"]
    sessions = _sessions(asset_dir, target)
    if identity["listing_date"] < sessions[0]:
        raise ValueError(
            "listing date precedes local trading-calendar coverage; "
            "provide a verified calendar or keep this ETF as UNAVAILABLE"
        )
    expected_sessions = [
        day for day in sessions
        if identity["listing_date"] <= day <= target
    ]
    latest_manifest_before = sha256(asset_dir / "manifest.json")
    current_session = OfflineSession() if offline else session
    owned_session = None
    if current_session is None:
        owned_session = requests.Session()
        current_session = owned_session
    try:
        tencent_archive = audit_dir / "tencent"
        tencent_archive.mkdir(parents=True, exist_ok=True)
        price_capture = collect_tencent_history(
            identity["provider_symbol"],
            identity["listing_date"],
            target,
            tencent_archive,
            session=current_session,
            offline=offline,
            interval=interval,
        )
        raw = price_capture["raw"]
        qfq = price_capture["qfq"]
        scan = scan_adjustment_differences(
            raw, qfq, sessions=sessions,
            start=identity["listing_date"], end=target,
        )
        write_json(audit_dir / "tencent/consistency.json", scan)
        if scan["classification"] == "INSUFFICIENT_DATA":
            raise ValueError(
                "Tencent raw/qfq history is incomplete for the required session range"
            )
        missing_sessions = sorted(set(expected_sessions) - set(raw))
        if missing_sessions:
            raise ValueError(
                f"Tencent raw history has unexplained missing sessions: "
                f"{len(missing_sessions)} sample={missing_sessions[:5]}"
            )

        cninfo_dir = audit_dir / "cninfo"
        disclosures = collect_disclosures(
            identity["provider_symbol"],
            identity["listing_date"],
            target,
            cninfo_dir,
            session=current_session,
            offline=offline,
            interval=interval,
        )
        facts, coverage, reviews, unresolved = identify_corporate_actions(
            disclosures, cninfo_dir, sessions, raw, identity["provider_symbol"]
        )
        if unresolved or not coverage.get("history_complete"):
            raise ValueError(
                "corporate action evidence unresolved: "
                + "; ".join(unresolved or disclosures.get("reasons", []))
            )
        overrides = dict(annual_report_overrides or {})
        overrides.update(_parse_overrides(annual_report_override_values))
        annual = verify_annual_reports(
            identity["provider_symbol"],
            disclosures,
            identity["listing_date"],
            target,
            audit_dir,
            session=current_session,
            offline=offline,
            interval=interval,
            report_overrides=overrides,
        )
        annual_ok = annual["status"] in {
            "PASS", "EVENTS_DISCLOSED", "NO_ANNUAL_REPORT_REQUIRED",
        }
        if annual["status"] == "EVENTS_DISCLOSED" and not facts:
            raise ValueError("annual reports disclose distributions but no official events were resolved")
        if not annual_ok:
            raise ValueError(f"annual report verification failed: {annual['status']}")
        coverage["annual_reports"] = {
            "status": annual["status"],
            "required_report_years": annual["required_report_years"],
            "missing_report_years": annual["missing_report_years"],
            "unexplained_share_change": annual["unexplained_share_change"],
            "verification_sha256": sha256(audit_dir / "annual_reports/verification.json"),
        }
        coverage["disclosure_index"] = {
            "complete": disclosures.get("complete"),
            "source": disclosures.get("source"),
            "announcements": len(disclosures.get("announcements", [])),
            "candidates": len(disclosures.get("candidates", [])),
            "reviews": reviews,
        }
        coverage["raw_qfq_scan"] = {
            "classification": scan["classification"],
            "close_differences": scan["close_differences"],
            "difference_intervals": scan["difference_intervals"],
        }
        coverage["listing_date"] = identity["listing_date"]
        coverage["exchange"] = identity["exchange"]
        coverage["name"] = identity["name"]
        coverage["symbol"] = identity["provider_symbol"]
        coverage["code"] = identity["symbol"]

        actions_dir = candidate_dir / "actions"
        actions_dir.mkdir(parents=True, exist_ok=True)
        events_path = actions_dir / "events.json"
        coverage_path = actions_dir / "coverage.json"
        write_json(events_path, facts)
        write_json(coverage_path, [coverage])
        events_sha = sha256(events_path)
        coverage_sha = sha256(coverage_path)
        evidence_audit = {
            "status": "CORPORATE_ACTION_EVIDENCE_VERIFIED",
            "target": target,
            "events_sha256": events_sha,
            "coverage_sha256": coverage_sha,
            "pilot": "ETF Full History Backfill generic engine",
            "coverage_start": identity["listing_date"],
            "coverage_end": target,
            "annual_report_verification_sha256": sha256(audit_dir / "annual_reports/verification.json"),
            "cninfo_index_sha256": sha256(cninfo_dir / "index.json"),
            "tencent_consistency_sha256": sha256(audit_dir / "tencent/consistency.json"),
            "disposition_counts": {
                item["disposition"]: sum(
                    1 for other in reviews if other["disposition"] == item["disposition"]
                )
                for item in reviews
            },
        }
        evidence_audit_path = candidate_dir / "evidence_audit.json"
        write_json(evidence_audit_path, evidence_audit)

        sessions_path = candidate_dir / "sessions.csv"
        write_csv(
            sessions_path,
            [("trade_date",),
             *((day,) for day in sessions)],
        )
        action_objects = []
        for fact in facts:
            action_objects.append(Action(
                effective=fact["effective_date"],
                previous_session=fact["previous_session"],
                kind=fact["kind"],
                amount=Decimal(
                    fact["cash_per_share"] if fact["kind"] == "cash"
                    else fact["new_to_old_ratio"]
                ),
            ))
        if len({fact["effective_date"] for fact in facts}) != len(facts):
            raise ValueError("same-day corporate actions require an issuer-evidenced joint rule")
        adjusted = adjust_affine(raw, action_objects, target)
        prices_rel = f"prices/{identity['provider_symbol']}.adjusted.csv"
        prices_path = candidate_dir / prices_rel
        prices_path.parent.mkdir(parents=True, exist_ok=True)
        rows = [(
            "trade_date", "close", "adjusted_close_unrounded", "raw_close",
            "scale_exact", "offset_exact", "price_basis", "adjustment_method",
        )]
        for day in sorted(raw):
            price, multiplier, offset = adjusted[day]
            unrounded = decimal_value(price)
            close = unrounded.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
            rows.append((
                day, f"{close:.3f}", str(unrounded), str(raw[day]),
                str(multiplier), str(offset), "adjusted_etf_close", "qfq",
            ))
        write_csv(prices_path, rows)
        prices_sha = sha256(prices_path)
        raw_missing_expected = scan["missing_expected_in_raw"]
        unexplained_missing = len(missing_sessions) + len(raw_missing_expected)
        qfq_differences = 0
        candidate_prices = {row[0]: Decimal(row[1]) for row in rows[1:]}
        for day in sorted(set(candidate_prices) & set(qfq)):
            if candidate_prices[day] != qfq[day]:
                qfq_differences += 1
        item = {
            "symbol": identity["symbol"],
            "provider_symbol": identity["provider_symbol"],
            "exchange": identity["exchange"],
            "name": identity["name"],
            "series_mode": "etf",
            "currency": "CNY",
            "source": "tencent_raw_day+aksignal_affine_engine",
            "source_endpoint": "newfqkline_get",
            "price_basis": "adjusted_etf_close",
            "price_basis_verified": False,
            "adjustment_method": "qfq",
            "target_date": target,
            "anchor_date": target,
            "quote_tick": "0.001",
            "rounding": "ROUND_HALF_UP",
            "listing_date": identity["listing_date"],
            "listing_date_verified": True,
            "listing_evidence": identity["listing_evidence"],
            "source_window_start": identity["listing_date"],
            "source_window_end": target,
            "point_in_time_verified": False,
            "validation_scope": "close_only",
            "quality_status": "ACCEPTED",
            "reasons": [],
            "raw_capture": {
                "key": f"{identity['provider_symbol']}.raw.full_history",
                "field": price_capture["raw_meta"]["field"],
                "explicit_qfq": price_capture["raw_meta"]["explicit_qfq"],
                "captures": price_capture["raw_meta"]["captures"],
            },
            "tencent_explicit_qfq": {
                "key": f"{identity['provider_symbol']}.qfq.full_history",
                "field": price_capture["qfq_meta"]["field"],
                "explicit_qfq": price_capture["qfq_meta"]["explicit_qfq"],
                "captures": price_capture["qfq_meta"]["captures"],
            },
            "first_trade_date": min(raw),
            "last_trade_date": max(raw),
            "trade_days": len(raw),
            "expected_trade_days": len(expected_sessions),
            "missing_trade_dates": missing_sessions,
            "corporate_action_status": coverage["status"],
            "corporate_action_history_complete": True,
            "event_count": len(facts),
            "applicable_event_count": len(facts),
            "events": facts,
            "applied_actions": facts,
            "same_day_order": {},
            "prices_csv": prices_rel,
            "prices_sha256": prices_sha,
            "metrics": {
                "observations": len(raw),
                "first_trade_date": min(raw),
                "last_trade_date": max(raw),
            },
        }
        calendar_hash = sha256(sessions_path)
        candidate_manifest = {
            "dataset": "etf_watchlist_adjusted_price",
            "pipeline_version": "1.1",
            "collection_version": "p3.3a-watchlist-1.1",
            "daily_version": "full-history-backfill-1.0",
            "as_of": target,
            "completed_through": target,
            "lookback_years": 2,
            "quality": {"status": "WATCHLIST_ACCEPTED_WITH_DECLARED_LIMITATIONS"},
            "evidence_audit": {
                "file": "evidence_audit.json",
                "sha256": sha256(evidence_audit_path),
            },
            "corporate_action_store": {
                "events_sha256": events_sha,
                "coverage_sha256": coverage_sha,
            },
            "adjustment_engine": {
                "version": "0.1",
                "method": "affine_cash_offset_and_split_factor",
                "anchor_date": target,
                "quote_tick": "0.001",
                "rounding": "ROUND_HALF_UP",
                "same_day_rule": "issuer-evidenced order only",
            },
            "calendar": {
                "csv": "sessions.csv",
                "csv_sha256": calendar_hash,
                "start": sessions[0],
                "end": sessions[-1],
            },
            "instruments": [item],
        }
        manifest_path = candidate_dir / "manifest.json"
        write_json(manifest_path, candidate_manifest)
        _, loaded_series = read_watchlist_adjusted_batch(
            manifest_path, date.fromisoformat(target), {identity["symbol"]}
        )
        if len(loaded_series[identity["symbol"]]["prices"]) != len(expected_sessions):
            raise ValueError("candidate readback row count does not equal expected sessions")
        if qfq_differences:
            raise ValueError(
                f"engine adjusted closes differ from Tencent qfq on {qfq_differences} sessions"
            )
        regression = regression_against_latest(
            identity, candidate_dir, prices_rel, target
        )
        if regression.get("status") == "FAIL":
            raise ValueError(
                f"candidate regression against latest failed: {regression.get('mismatch_count')}"
            )
        write_json(audit_dir / "actions/events.json", facts)
        write_json(audit_dir / "actions/coverage.json", [coverage])
        write_json(audit_dir / "evidence_audit.json", evidence_audit)
        write_json(audit_dir / "regression_against_latest.json", regression)
        receipt = {
            "task": "ETF Full History Backfill — generic engine",
            "status": "ACCEPTED",
            "symbol": identity["provider_symbol"],
            "code": identity["symbol"],
            "name": identity["name"],
            "listing_date": identity["listing_date"],
            "source_window_start": identity["listing_date"],
            "source_window_end": target,
            "anchor_date": target,
            "price_basis": "adjusted_etf_close",
            "adjustment_method": "qfq",
            "price_rows": len(raw),
            "first_trade_date": min(raw),
            "last_trade_date": max(raw),
            "expected_sessions": len(expected_sessions),
            "unexplained_missing_sessions": unexplained_missing,
            "unexplained_adjustment_differences": qfq_differences,
            "corporate_action_history_coverage": "PASS" if coverage["history_complete"] else "FAIL",
            "corporate_action_status": coverage["status"],
            "coverage_start": coverage["coverage_start"],
            "coverage_end": coverage["coverage_end"],
            "full_history_status": "COMPLETE",
            "annual_reports": {
                "status": annual["status"],
                "required_report_years": annual["required_report_years"],
                "missing_report_years": annual["missing_report_years"],
                "unexplained_share_change": annual["unexplained_share_change"],
                "no_cash_distributions_confirmed": annual["no_cash_distributions_confirmed"],
                "verification": str((audit_dir / "annual_reports/verification.json").relative_to(root)),
            },
            "cninfo_index": {
                "complete": disclosures.get("complete"),
                "source": disclosures.get("source"),
                "announcements": len(disclosures.get("announcements", [])),
                "candidates": len(disclosures.get("candidates", [])),
                "reviews": reviews,
            },
            "raw_qfq_scan": scan,
            "tencent_raw_qfq_consistency": {
                "status": "PASS" if scan["classification"] != "INSUFFICIENT_DATA" else "INSUFFICIENT_DATA",
                "classification": scan["classification"],
                "common_dates": scan["common_dates"],
                "close_differences": scan["close_differences"],
            },
            "regression_against_latest": regression,
            "candidate": {
                "directory": str(candidate_dir.relative_to(root)),
                "manifest": str(manifest_path.relative_to(root)),
                "manifest_sha256": sha256(manifest_path),
                "prices_sha256": prices_sha,
                "evidence_audit_sha256": sha256(evidence_audit_path),
            },
            "latest_untouched": {
                "path": str(asset_dir.relative_to(root)),
                "manifest_sha256": latest_manifest_before,
                "manifest_sha256_after": sha256(asset_dir / "manifest.json"),
            },
            "audit_directory": str(audit_dir.relative_to(root)),
        }
        if receipt["latest_untouched"]["manifest_sha256"] != receipt["latest_untouched"]["manifest_sha256_after"]:
            raise ValueError("latest published asset changed during isolated backfill")
        write_json(audit_dir / "acceptance_receipt.json", receipt)
        write_json(candidate_dir / "acceptance_receipt.json", receipt)
        return receipt
    finally:
        if owned_session is not None:
            owned_session.close()


def scan_history_code(code, *, target=None, root=ROOT, offline=False, session=None, interval=0.1):
    """Raw/qfq consistency scan only, for coverage diagnosis and audit inventories."""
    root = Path(root).resolve()
    identity = resolve_identity(code, root)
    target = target or identity["target"]
    sessions = _sessions(identity["asset_dir"], target)
    scan_archive = (
        root / AUDIT_ROOT / "_raw_qfq_scan"
        / target.replace("-", "") / identity["symbol"]
    )
    scan_archive.mkdir(parents=True, exist_ok=True)
    own = None
    current = session
    if current is None:
        if offline:
            current = OfflineSession()
        else:
            own = requests.Session()
            current = own
    try:
        capture = collect_tencent_history(
            identity["provider_symbol"], identity["listing_date"], target,
            scan_archive, session=current, offline=offline, interval=interval,
        )
    finally:
        if own is not None:
            own.close()
    scan = scan_adjustment_differences(
        capture["raw"], capture["qfq"], sessions=sessions,
        start=identity["listing_date"], end=target,
    )
    result = {
        "symbol": identity["provider_symbol"],
        "code": identity["symbol"],
        "name": identity["name"],
        "listing_date": identity["listing_date"],
        "target": target,
        "classification": scan["classification"],
        "scan": scan,
    }
    write_json(scan_archive / "scan.json", result)
    return result


__all__ = ["run_backfill", "scan_history_code"]
