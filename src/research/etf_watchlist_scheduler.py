"""Deterministic Shanghai-time launchd polling and bounded publication retries."""
from datetime import date, datetime, time
from hashlib import sha256
import argparse
import json
from pathlib import Path
import plistlib
import subprocess

from src.common.batch_release import atomic_json
from src.market_facts.calendar import SessionCalendar, export_model_calendars
from src.research import etf_watchlist_daily as daily

LABEL = "com.aksignal.etf-watchlist-daily"
SLOTS = (time(20, 30), time(21), time(21, 30))
RETRYABLE = {"SOURCE_NOT_READY", "TRANSIENT_NETWORK", "TEMPORARY_SOURCE", "INTERRUPTED"}


def poll(at, state, run):
    local = at.astimezone(daily.SHANGHAI)
    calendar = SessionCalendar.load(daily.CALENDAR)
    target = local.date()
    due = [slot for slot in SLOTS if slot <= local.time()]
    if not due:
        return {"status": "WAITING", "target": str(target)}
    slot = due[-1].strftime("%H%M")
    # Poll only within the scheduled minute. A sleeping machine waits for the next slot.
    if (local.hour, local.minute) != (due[-1].hour, due[-1].minute):
        return {"status": "WAITING", "target": str(target)}
    if not calendar.start <= target <= calendar.end:
        raise ValueError(f"Shanghai trading calendar expired or outside coverage: {calendar.end}")
    if target not in calendar.days:
        return {"status": "NON_TRADING_DAY", "target": str(target)}
    with daily.lock_state(state / "scheduler"):
        directory = state / "scheduler" / target.isoformat()
        receipt = directory / f"{slot}.json"
        if receipt.exists():
            return {"status": "ALREADY_ATTEMPTED", "target": str(target), "slot": slot}
        history = [daily.store.read_json(path) for path in sorted(directory.glob("*.json"))]
        if history:
            prior = history[-1]
            if prior.get("failure_class") not in RETRYABLE:
                return {"status": "RETRY_SKIPPED", "target": str(target), "slot": slot}
        published = daily.release_path(state)
        if published and daily.current_date(published) >= target:
            return {"status": "ALREADY_PUBLISHED", "target": str(target), "slot": slot}
        result = {"status": "RUNNING", "failure_class": "INTERRUPTED", "target": str(target),
                  "slot": slot, "attempted_at": local.isoformat()}
        atomic_json(receipt, result)
        result.update(run())
        result["finished_at"] = datetime.now(daily.SHANGHAI).isoformat()
        if result["status"] != "FAILED":
            result.pop("failure_class", None)
        atomic_json(receipt, result)
        return result


def run_production():
    command = ["/usr/bin/make", "watchlist-daily", "WATCHLIST_FLAGS=--publish"]
    completed = subprocess.run(command, cwd=daily.ROOT, text=True, capture_output=True)
    try:
        return json.loads(completed.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return {"status": "FAILED", "failure_class": "NON_RETRYABLE",
                "error": (completed.stderr or completed.stdout)[-1000:]}


def render_agent(root):
    log = root / "data/sources/etf_adjusted/v1.1/watchlist_daily/scheduler/agent.log"
    return {
        "Label": LABEL,
        "ProgramArguments": [str(root / ".venv/bin/python"), "-m",
                             "src.research.etf_watchlist_scheduler"],
        "WorkingDirectory": str(root),
        "StartInterval": 30,
        "RunAtLoad": True,
        "StandardOutPath": str(log), "StandardErrorPath": str(log),
        "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--render-plist", type=Path)
    parser.add_argument("--calendar-year", type=int)
    parser.add_argument("--calendar-output", type=Path)
    parser.add_argument("--reviewed-sessions", type=Path)
    args = parser.parse_args()
    if args.render_plist:
        args.render_plist.write_bytes(plistlib.dumps(render_agent(daily.ROOT)))
        return
    if args.calendar_year:
        if not args.calendar_output:
            parser.error("--calendar-year requires an isolated --calendar-output")
        if args.calendar_output.resolve() == daily.CALENDAR.parent.resolve():
            parser.error("stage the annual calendar outside the active configuration")
        existing = SessionCalendar.load(daily.CALENDAR)
        if args.calendar_year != existing.end.year + 1:
            parser.error("generate the year immediately following the current calendar")
        if args.reviewed_sessions:
            source = daily.store.read_json(args.reviewed_sessions)
            closes = source["closes"]
            if (source["year"] != args.calendar_year or not source["source"].startswith("https://")
                    or not closes or any(date.fromisoformat(day).year != args.calendar_year
                                         or date.fromisoformat(day).weekday() >= 5
                                         or datetime.fromisoformat(close).tzinfo is None
                                         or str(datetime.fromisoformat(close).astimezone(daily.SHANGHAI).date()) != day
                                         for day, close in closes.items())):
                raise ValueError("invalid reviewed annual session input")
            all_closes = {**existing.closes, **closes}
            payload = {"exchange": existing.exchange, "start": str(existing.start),
                       "end": f"{args.calendar_year}-12-31", "version": f"reviewed:{args.calendar_year}",
                       "authority": "reviewed_annual_schedule", "source": source["source"],
                       "sessions": sorted(all_closes), "closes": all_closes}
            payload["sha256"] = sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
            atomic_json(args.calendar_output / "XSHG.json", payload)
        else:
            export_model_calendars(args.calendar_output, existing.start,
                                   date(args.calendar_year, 12, 31))
        staged = SessionCalendar.load(args.calendar_output / "XSHG.json")
        if {day: close for day, close in staged.closes.items() if day <= str(existing.end)} != existing.closes:
            raise ValueError("proposed calendar changes prior sessions; review before activation")
        print(json.dumps({"status": "STAGED", "valid_through": str(staged.end),
                          "sha256": staged.digest}))
        return
    at = datetime.now(daily.SHANGHAI)
    try:
        result = poll(at, daily.STATE, run_production)
    except (OSError, ValueError, KeyError) as exc:
        result = {"status": "FAILED", "target": str(at.date()),
                  "failure_class": "NON_RETRYABLE", "error": str(exc)}
    if result["status"] not in {"WAITING", "NON_TRADING_DAY", "ALREADY_ATTEMPTED"}:
        print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
