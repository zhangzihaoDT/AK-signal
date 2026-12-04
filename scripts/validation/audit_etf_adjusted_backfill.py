"""Audit a shadow backfill and run HPR for the complete frozen roster."""
import argparse
from collections import Counter, defaultdict
from datetime import date
import json
from pathlib import Path

from src.common.indicators.hpr import scan as calculate_hpr
from src.market_facts.calendar import SessionCalendar
from src.market_facts.etf_adjusted import read_adjusted_manifest
from src.market_facts.etf_adjusted_backfill import validate_backfill
from src.market_facts.etf_adjusted_collect import write_json
from src.market_facts.etf_adjusted_plan import sha, window_start

ROOT = Path(__file__).resolve().parents[2]
COMPLETE_WINDOWS = {"FULL", "PARTIAL_LISTING"}


def read_json(path):
    return json.loads(path.read_text())


def audit(plan_path, batch, output, earlier_reports=(), diagnostics_path=None):
    plan = read_json(plan_path)
    target, _, _ = validate_backfill(plan)
    report_path = batch / "collection_report.json"
    report = read_json(report_path)
    manifest_path = batch / "manifest.json"
    manifest = read_adjusted_manifest(manifest_path, target)
    manifest_hash = sha(manifest_path)
    if (report["target"] != str(target)
            or report["candidate_manifest"] != {"path": "manifest.json", "sha256": manifest_hash}
            or read_json(batch / "plan.json") != plan):
        raise ValueError("candidate report, manifest and frozen plan differ")

    records = {row["provider_symbol"]: row for row in plan["records"]}
    coverage = {row["provider_symbol"]: row for row in report["coverage"]}
    prices = {row["provider_symbol"]: row for row in manifest["instruments"]}
    if (len(coverage) != len(report["coverage"]) or coverage.keys() != records.keys()
            or not prices.keys() <= records.keys()
            or len(prices) != report["available_symbols"]):
        raise ValueError("candidate coverage differs from frozen roster")
    calendar_path = batch / "calendar.source.json"
    if sha(calendar_path) != report["signature"]["calendar_sha256"]:
        raise ValueError("candidate calendar digest differs from receipt")
    calendar = SessionCalendar.load(calendar_path)
    if manifest["calendar"]["source_sha256"] != calendar.digest:
        raise ValueError("manifest references a different calendar")

    attempts_by_symbol = defaultdict(list)
    observations = {}
    runs = []
    for path in dict.fromkeys([*(p.resolve() for p in earlier_reports), report_path.resolve()]):
        previous = read_json(path)
        if previous["target"] != str(target) or previous["planned_slots"] != len(records):
            raise ValueError(f"incompatible earlier report: {path}")
        runs.extend(previous.get("runs", [previous["run"]]))
        old_checkpoint = None
        for row in previous["coverage"]:
            symbol = row["provider_symbol"]
            if row.get("actual_sessions") is not None:
                observations[symbol] = row
            attempts = row.get("attempts")
            if attempts is None and row.get("attempt_count"):
                if old_checkpoint is None:
                    old_checkpoint = read_json(path.with_name("checkpoint.json"))
                    if old_checkpoint["signature"] != previous["signature"]:
                        raise ValueError("earlier checkpoint differs from report")
                attempts = [
                    {key: attempt[key] for key in ("phase", "status", "started_at", "saved_at", "error_type")
                     if key in attempt}
                    for attempt in old_checkpoint["records"][symbol]["attempts"]
                ]
            attempts_by_symbol[symbol].extend(attempts or [])

    retries = sum(count - 1 for attempts in attempts_by_symbol.values()
                  for count in Counter(attempt["phase"] for attempt in attempts).values())
    diagnostics = read_json(diagnostics_path) if diagnostics_path else []
    for item in diagnostics:
        attempts_by_symbol[item["provider_symbol"]].append(item)
    quota_blocked = any(item.get("provider_code") == 301607 for item in diagnostics)
    rows = []
    hpr_specs = []
    for symbol, identity in records.items():
        receipt = coverage[symbol]
        listing = identity["listing_date"]
        spec = prices.get(symbol)
        status = receipt["status"]
        if status == "REQUEST_BUDGET_EXHAUSTED" and quota_blocked:
            status = "MONTHLY_HISTORY_QUOTA_EXHAUSTED"
        expected = ([str(day) for day in calendar.days
                     if max(window_start(target), date.fromisoformat(listing)) <= day <= target]
                    if listing else None)
        if spec is not None:
            if (spec["listing_date"] != listing
                    or spec["expected_trade_days"] != len(expected)
                    or spec["trade_days"] + len(spec["missing_trade_dates"]) != len(expected)
                    or not set(spec["missing_trade_dates"]) <= set(expected)):
                raise ValueError(f"{symbol}: candidate listing or session accounting differs")
            hpr_specs.append({**spec, "prices_csv": str((batch / spec["prices_csv"]).resolve()),
                              "calendar_csv": str((batch / spec["calendar_csv"]).resolve())})
            missing = spec["missing_trade_dates"]
        else:
            hpr_specs.append({"symbol": symbol[:6], "provider_symbol": symbol, "series_mode": "etf",
                              "price_basis": "adjusted_etf_close", "adjustment_method": "qfq",
                              "listing_date": listing or None, "listing_date_verified": bool(listing),
                              "point_in_time_verified": False})
            observation = observations.get(symbol)
            missing = observation["missing_dates"] if observation else expected
        attempts = attempts_by_symbol[symbol]
        rows.append({**identity, "status": status, "hpr_input_available": spec is not None,
                     "expected_sessions": None if expected is None else len(expected),
                     "available_sessions": 0 if spec is None else spec["trade_days"],
                     "archived_sessions": observations.get(symbol, {}).get("actual_sessions"),
                     "missing_dates": missing, "attempts_with_detail": attempts,
                     "recorded_elapsed_seconds": round(sum(x.get("elapsed_seconds") or 0 for x in attempts), 3),
                     "candidate_reused_from": receipt.get("reused_from")})

    output.mkdir(parents=True, exist_ok=True)
    hpr_manifest = output / "hpr_roster_manifest.json"
    hpr_output = output / "hpr_roster_results.json"
    write_json(hpr_manifest, {"as_of": str(target), "completed_through": str(target),
                              "lookback_years": 2, "instruments": hpr_specs})
    hpr_manifest_data = read_json(hpr_manifest)
    hpr = calculate_hpr(
        hpr_manifest_data, base_dir=hpr_manifest.parent, as_of=str(target),
    )
    hpr_output.write_text(
        json.dumps(hpr, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    if hpr["engine_version"] != "1.4.1" or hpr["summary"]["total"] != len(records):
        raise ValueError("unexpected HPR version or denominator")

    listed = sum(bool(row["listing_date"]) for row in rows)
    complete = sum(row["status"] in COMPLETE_WINDOWS for row in rows)
    calls = sum(run["sdk_operation_attempts"] for run in runs) + len(diagnostics)
    request_failures = sum(attempt["status"] == "REQUEST_FAILED"
                           for attempts in attempts_by_symbol.values() for attempt in attempts)
    if sum(len(attempts) for attempts in attempts_by_symbol.values()) != calls:
        raise ValueError("SDK operation totals differ from recorded symbol attempts")
    summary = {
        "status": report["status"], "target": str(target), "roster_date": plan["roster_date"],
        "roster_denominator": len(records), "listing_dates_verified": listed,
        "candidate_symbols": len(prices), "complete_window_symbols": complete,
        "coverage_rates": {"listing_evidence": listed / len(records),
                           "target_close": len(prices) / len(records),
                           "complete_windows": complete / len(records)},
        "sessions_with_verified_listing": {
            "expected": sum(row["expected_sessions"] or 0 for row in rows),
            "available": sum(row["available_sessions"] for row in rows),
        },
        "status_counts": dict(Counter(row["status"] for row in rows)),
        "sdk_operation_attempts": calls, "diagnostic_operations": len(diagnostics),
        "sdk_request_failures": request_failures, "collector_retries": retries,
        "known_rate_limit_failures": sum(attempt.get("provider_code") == 301606
                                         for attempts in attempts_by_symbol.values() for attempt in attempts),
        "collector_elapsed_seconds": round(sum(run["elapsed_seconds"] for run in runs), 3),
        "reuse_candidates": report.get("reuse_candidates", []),
        "runs": runs, "diagnostics": diagnostics, "candidate_manifest_sha256": manifest_hash,
        "candidate_manifest_path": str(manifest_path), "coverage_report_sha256": sha(report_path),
        "plan_sha256": sha(plan_path), "hpr_manifest_sha256": sha(hpr_manifest),
        "hpr_results_sha256": sha(hpr_output), "hpr_engine_version": hpr["engine_version"],
        "hpr_summary": hpr["summary"], "coverage": rows,
    }
    write_json(output / "acceptance_receipt.json", summary)
    return {key: value for key, value in summary.items() if key != "coverage"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--batch", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--earlier-report", action="append", type=Path, default=[])
    parser.add_argument("--diagnostics", type=Path)
    args = parser.parse_args()
    result = audit(args.plan, args.batch, args.output, args.earlier_report, args.diagnostics)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
