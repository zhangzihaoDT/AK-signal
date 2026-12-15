"""Read-only public data coverage checks and explicit on-demand production."""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from ..admission import validate_asset_admission
from ..identity import CANDIDATE_ROOT, WATCHLIST_STATE, normalize_code, resolve_identity
from ..io import ROOT, read_json, sha256
from ..readers import read_watchlist_adjusted_batch
from .backfill import run_backfill


def _normalize_request(requirements_or_codes, start, end):
    if isinstance(requirements_or_codes, dict):
        codes = requirements_or_codes.get("symbols", requirements_or_codes.get("codes"))
        start = requirements_or_codes.get("start", requirements_or_codes.get("start_date", start))
        end = requirements_or_codes.get("end", requirements_or_codes.get("end_date", end))
        if codes is None:
            raise ValueError("requirement declaration must contain symbols or codes")
    else:
        codes = requirements_or_codes
    if isinstance(codes, str):
        codes = [codes]
    codes = list(codes or [])
    if not codes:
        raise ValueError("at least one ETF code is required")
    if start is not None:
        parsed = date.fromisoformat(start)
        if parsed.isoformat() != start:
            raise ValueError("start must be ISO YYYY-MM-DD")
    if end is not None:
        parsed = date.fromisoformat(end)
        if parsed.isoformat() != end:
            raise ValueError("end must be ISO YYYY-MM-DD")
    if start is not None and end is not None and start > end:
        raise ValueError("start is after end")
    seen = set()
    normalized = []
    for code in codes:
        normalized_code, suffix = normalize_code(code)
        key = (normalized_code, suffix)
        if key in seen:
            continue
        seen.add(key)
        normalized.append(code)
    return normalized, start, end


def _candidate_manifest_paths(root: Path, code: str):
    base = root / CANDIDATE_ROOT
    if not base.is_dir():
        return []
    found = []
    for stamp in sorted((p for p in base.iterdir() if p.is_dir()), reverse=True):
        path = stamp / code / "manifest.json"
        if path.is_file():
            found.append(path)
    return found


def _validate_asset(manifest_path: Path, root: Path, code: str,
                    required_start: date, required_end: date):
    manifest_path = manifest_path.resolve()
    relative_manifest = str(manifest_path.relative_to(root))
    try:
        admission = validate_asset_admission(manifest_path, root=root)
        raw_manifest = read_json(manifest_path)
        target = date.fromisoformat(raw_manifest["as_of"])
        manifest, series = read_watchlist_adjusted_batch(
            manifest_path, target, {code}
        )
        if code not in series:
            raise ValueError(f"requested symbol missing: {code}")
        value = series[code]
        prices = value["prices"]
        spec = next(
            item for item in manifest["instruments"] if item.get("symbol") == code
        )
        first_day = prices[0]["trade_date"]
        last_day = prices[-1]["trade_date"]
        asset_start = date.fromisoformat(value["source_window_start"])
        asset_end = date.fromisoformat(value["source_window_end"])
        calendar_spec = raw_manifest.get("calendar") or {}
        calendar_start = date.fromisoformat(calendar_spec["start"])
        calendar_end = date.fromisoformat(calendar_spec["end"])
        if calendar_start > required_start or calendar_end < required_end:
            raise ValueError("asset trading calendar does not cover requested window")
        calendar_days = value["calendar"]
        if (not calendar_days or calendar_start != calendar_days[0]
                or calendar_end != calendar_days[-1]):
            raise ValueError("asset trading calendar declared bounds do not match its file")
        if asset_start > first_day:
            raise ValueError("source window starts after first price")
        if asset_end > last_day:
            raise ValueError("source window ends after last price")
        coverage_start = max(required_start, asset_start)
        coverage_end = min(required_end, asset_end)
        expected_sessions = {
            day for day in calendar_days if coverage_start <= day <= coverage_end
        }
        price_sessions = {row["trade_date"] for row in prices}
        missing_sessions = expected_sessions - price_sessions
        missing_dates = set(spec.get("missing_trade_dates") or [])
        suspension_evidence = spec.get("suspension_evidence") or []
        if missing_dates and spec.get("quality_status") != "ACCEPTED_OFFICIAL_SUSPENSION":
            raise ValueError("missing sessions require accepted official-suspension quality")
        evidenced_suspensions = {
            item.get("suspension_date")
            for item in suspension_evidence
            if item.get("status") == "OFFICIAL_FULL_DAY_SUSPENSION"
            and item.get("scope") == "FULL_SESSION"
            and item.get("code") == code
            and isinstance(item.get("document_sha256"), str)
            and re.fullmatch(r"[0-9a-f]{64}", item["document_sha256"])
            and item.get("url")
        }
        if missing_dates - evidenced_suspensions:
            raise ValueError(
                "manifest declares missing sessions without verified suspension evidence"
            )
        declared_suspension_days = {date.fromisoformat(day) for day in missing_dates}
        if declared_suspension_days - set(calendar_days):
            raise ValueError("declared suspension dates are not trading-calendar sessions")
        evidenced_suspension_days = {
            date.fromisoformat(day) for day in evidenced_suspensions
        }
        unexplained = missing_sessions - evidenced_suspension_days
        if unexplained:
            raise ValueError(
                "price series has unexplained missing trading sessions: "
                + ", ".join(sorted(day.isoformat() for day in unexplained)[:5])
            )
        if evidenced_suspensions - missing_dates:
            raise ValueError(
                "suspension evidence is not bound to a declared missing session"
            )
        return {
            "valid": True,
            "manifest": relative_manifest,
            "manifest_sha256": sha256(manifest_path),
            "admission": admission,
            "dataset": manifest.get("dataset"),
            "pipeline_version": manifest.get("pipeline_version"),
            "as_of": target.isoformat(),
            "source_window_start": value["source_window_start"],
            "source_window_end": value["source_window_end"],
            "first_trade_date": first_day.isoformat(),
            "last_trade_date": last_day.isoformat(),
            "trade_days": len(prices),
            "covered_sessions": len(expected_sessions - missing_sessions),
            "suspended_sessions": len(missing_sessions),
            "quality_status": value["quality_status"],
            "corporate_action_status": value["corporate_action_status"],
            "corporate_action_history_complete": value["corporate_action_history_complete"],
            "asset_start": asset_start,
            "asset_end": asset_end,
            "first_day": first_day,
            "last_day": last_day,
        }
    except Exception as exc:
        return {
            "valid": False,
            "manifest": relative_manifest,
            "error": f"{type(exc).__name__}: {exc}",
        }


def _public_source(asset: dict, *, published: bool, kind: str):
    return {
        "kind": kind,
        "published": published,
        "manifest": asset["manifest"],
        "manifest_sha256": asset["manifest_sha256"],
        "admission": asset["admission"],
        "dataset": asset["dataset"],
        "pipeline_version": asset["pipeline_version"],
        "as_of": asset["as_of"],
        "source_window_start": asset["source_window_start"],
        "source_window_end": asset["source_window_end"],
        "first_trade_date": asset["first_trade_date"],
        "last_trade_date": asset["last_trade_date"],
        "trade_days": asset["trade_days"],
        "covered_sessions": asset["covered_sessions"],
        "suspended_sessions": asset["suspended_sessions"],
        "quality_status": asset["quality_status"],
        "corporate_action_status": asset["corporate_action_status"],
        "corporate_action_history_complete": asset["corporate_action_history_complete"],
    }


def check_coverage(
    requirements_or_codes,
    *,
    start: str | None = None,
    end: str | None = None,
    root: Path = ROOT,
):
    """Read-only check whether accepted assets cover declared research needs.

    This function never fetches data, writes files, produces candidates or
    publishes an asset. Accepted isolated full-history candidates are visible
    as ``published=false`` sources; the formal ``latest`` release is preferred
    whenever it already covers the requested window.
    """
    root = Path(root).resolve()
    codes, start, end = _normalize_request(requirements_or_codes, start, end)
    results = []
    for raw_code in codes:
        entry = {
            "code": None,
            "symbol": None,
            "requested_code": raw_code,
            "required_window": {"start": start, "end": end},
            "status": "UNAVAILABLE",
            "action": "UNIDENTIFIED",
            "covered": False,
            "source": None,
            "issues": [],
            "candidates": [],
        }
        try:
            identity = resolve_identity(raw_code, root)
            code = identity["symbol"]
            entry.update(code=code, symbol=identity["provider_symbol"],
                         listing_date=identity["listing_date"])
            required_end_text = end or identity["target"]
            required_start_text = start or identity["listing_date"]
            required_start = date.fromisoformat(required_start_text)
            required_end = date.fromisoformat(required_end_text)
            entry["required_window"] = {
                "start": required_start_text, "end": required_end_text,
            }
            if required_start > required_end:
                raise ValueError("required start is after required end")
            listing = date.fromisoformat(identity["listing_date"])
            if required_start < listing:
                entry.update(status="INVALID_REQUIREMENT", action="NONE",
                             issues=["requested_start_precedes_listing_date"])
                results.append(entry)
                continue
            target_day = date.fromisoformat(identity["target"])
            if required_end > target_day:
                entry.update(status="UNAVAILABLE", action="WAIT_FOR_CALENDAR",
                             issues=["requested_end_exceeds_verified_calendar"])
                results.append(entry)
                continue

            observed_sources = []
            latest_manifest = identity["asset_dir"] / "manifest.json"
            if latest_manifest.is_file():
                asset = _validate_asset(
                    latest_manifest, root, code, required_start, required_end
                )
                if asset["valid"]:
                    observed_sources.append({
                        **asset, "published": True, "kind": "published_latest",
                    })
                else:
                    entry["issues"].append(
                        f"published_latest_invalid: {asset['error']}"
                    )
                    entry["candidates"].append({
                        "kind": "published_latest", "valid": False,
                        "manifest": asset["manifest"], "error": asset["error"],
                    })
            for path in _candidate_manifest_paths(root, code):
                asset = _validate_asset(
                    path, root, code, required_start, required_end
                )
                if asset["valid"]:
                    observed_sources.append({
                        **asset, "published": False,
                        "kind": "accepted_full_history_candidate",
                    })
                else:
                    entry["issues"].append(
                        f"candidate_invalid: {asset['manifest']}: {asset['error']}"
                    )
                    entry["candidates"].append({
                        "kind": "accepted_full_history_candidate", "valid": False,
                        "manifest": asset["manifest"], "error": asset["error"],
                    })

            if not observed_sources:
                if any(not item["valid"] for item in entry["candidates"]):
                    entry.update(status="INVALID", action="REPAIR")
                else:
                    entry.update(status="MISSING", action="INITIALIZE")
                results.append(entry)
                continue

            def covers(source):
                return (source["asset_start"] <= required_start
                        and source["asset_end"] >= required_end
                        and source["first_day"] <= required_start
                        and source["last_day"] >= required_end)

            covering = [source for source in observed_sources if covers(source)]
            ordered = sorted(
                covering,
                key=lambda item: (item["published"], item["as_of"]),
                reverse=True,
            )
            diagnostics = []
            rejected_diagnostics = list(entry["candidates"])
            for source in observed_sources:
                diagnostics.append({
                    "kind": source["kind"],
                    "published": source["published"],
                    "manifest": source["manifest"],
                    "manifest_sha256": source["manifest_sha256"],
                    "valid": True,
                    "covers": covers(source),
                    "source_window_start": source["source_window_start"],
                    "source_window_end": source["source_window_end"],
                })
            entry["candidates"] = rejected_diagnostics + diagnostics
            if ordered:
                selected = ordered[0]
                entry.update(
                    status="COVERED",
                    action="NONE",
                    covered=True,
                    source=_public_source(
                        selected, published=selected["published"], kind=selected["kind"]
                    ),
                )
                results.append(entry)
                continue

            best = sorted(
                observed_sources,
                key=lambda item: (
                    item["published"], item["asset_start"], item["asset_end"]
                ),
                reverse=True,
            )[0]
            missing_start = best["asset_start"] > required_start or best["first_day"] > required_start
            missing_end = best["asset_end"] < required_end or best["last_day"] < required_end
            entry["source"] = _public_source(
                best, published=best["published"], kind=best["kind"]
            )
            entry["covered"] = False
            entry["gaps"] = {
                "missing_start": missing_start,
                "missing_end": missing_end,
                "required_start": required_start_text,
                "required_end": required_end_text,
                "available_start": best["source_window_start"],
                "available_end": best["source_window_end"],
            }
            if missing_start:
                action = "FILL_HISTORY"
            elif missing_end:
                action = "UPDATE"
            else:
                action = "REPAIR"
            entry["status"] = "INCOMPLETE"
            entry["action"] = action
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            entry.update(
                status="UNAVAILABLE",
                action="UNIDENTIFIED",
                issues=[f"{type(exc).__name__}: {exc}"],
            )
        results.append(entry)

    covered_count = sum(1 for item in results if item["covered"])
    unavailable = sum(1 for item in results if item["status"] in {"UNAVAILABLE", "INVALID_REQUIREMENT"})
    if covered_count == len(results):
        status = "COVERED"
    elif unavailable == len(results):
        status = "UNAVAILABLE"
    else:
        status = "ACTION_REQUIRED"
    return {
        "read_only": True,
        "requirements": {"codes": codes, "start": start, "end": end},
        "status": status,
        "covered": covered_count == len(results),
        "summary": {
            "requested": len(results),
            "covered": covered_count,
            "action_required": sum(
                1 for item in results if item["status"] in {"MISSING", "INCOMPLETE", "INVALID"}
            ),
            "unavailable": unavailable,
            "actions": {
                action: sum(1 for item in results if item["action"] == action)
                for action in sorted({item["action"] for item in results})
            },
        },
        "results": results,
    }


def ensure_coverage(
    requirements_or_codes,
    *,
    start: str | None = None,
    end: str | None = None,
    root: Path = ROOT,
    offline: bool = False,
    session=None,
    interval: float = 0.1,
    execute: bool = True,
    dry_run: bool = False,
    archive_dirs: dict[str, Path] | None = None,
    candidate_dirs: dict[str, Path] | None = None,
    annual_report_overrides: dict[str, str] | None = None,
    annual_report_override_values: list[str] | None = None,
):
    """Explicit on-demand production entry for declared data requirements.

    The asset layer decides between initialisation, history backfill, update or
    repair. Production writes an accepted isolated candidate only; it never
    switches the published ``latest`` pointer. Pass ``execute=False`` (or
    ``dry_run=True``) to obtain the action plan without producing anything.
    """
    root = Path(root).resolve()
    execute = bool(execute and not dry_run)
    before = check_coverage(requirements_or_codes, start=start, end=end, root=root)
    if before["status"] == "COVERED":
        return {
            "status": "COVERED",
            "executed": False,
            "published": False,
            "data_publishing": "NOT_PERFORMED",
            "requirements": before["requirements"],
            "before": before,
            "results": [],
            "summary": before["summary"],
        }
    results = []
    failed = False
    planned = False
    for item in before["results"]:
        base = {
            "code": item.get("code"),
            "symbol": item.get("symbol"),
            "action": item["action"],
            "required_window": item["required_window"],
        }
        if item["status"] == "COVERED":
            results.append({**base, "status": "COVERED", "source": item["source"]})
            continue
        if item["action"] not in {"INITIALIZE", "FILL_HISTORY", "UPDATE", "REPAIR"}:
            results.append({
                **base,
                "status": "UNAVAILABLE",
                "issues": item.get("issues", []),
            })
            failed = True
            continue
        if not execute:
            planned = True
            results.append({**base, "status": "PLANNED"})
            continue
        code = item["code"]
        try:
            receipt = run_backfill(
                code,
                target=item["required_window"]["end"],
                root=root,
                archive_dir=(archive_dirs or {}).get(code),
                candidate_dir=(candidate_dirs or {}).get(code),
                offline=offline,
                session=session,
                interval=interval,
                annual_report_overrides=annual_report_overrides,
                annual_report_override_values=annual_report_override_values,
            )
            after = check_coverage(
                [code],
                start=item["required_window"]["start"],
                end=item["required_window"]["end"],
                root=root,
            )
            ok = after["results"][0]["status"] == "COVERED"
            results.append({
                **base,
                "status": "ENSURED" if ok else "FAILED",
                "receipt": receipt,
                "coverage_after": after["results"][0],
                "published": False,
            })
            if not ok:
                failed = True
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            failed = True
            results.append({
                **base,
                "status": "FAILED",
                "error": f"{type(exc).__name__}: {exc}",
            })
    if failed:
        status = "FAILED"
    elif planned:
        status = "PLAN_ONLY"
    elif any(item["status"] == "ENSURED" for item in results):
        status = "ENSURED"
    elif all(item["status"] == "COVERED" for item in results):
        status = "COVERED"
    else:
        status = "FAILED"
    return {
        "status": status,
        "executed": execute,
        "published": False,
        "data_publishing": "NOT_PERFORMED",
        "requirements": before["requirements"],
        "before": before,
        "results": results,
        "summary": {
            "requested": len(results),
            "covered": sum(item["status"] == "COVERED" for item in results),
            "produced": sum(item["status"] == "ENSURED" for item in results),
            "planned": sum(item["status"] == "PLANNED" for item in results),
            "failed": sum(item["status"] in {"FAILED", "UNAVAILABLE"} for item in results),
        },
    }


__all__ = ["check_coverage", "ensure_coverage"]
