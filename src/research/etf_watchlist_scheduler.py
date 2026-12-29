"""Deterministic Shanghai-time launchd polling and bounded publication retries."""
from datetime import date, datetime, timedelta
from hashlib import sha256
import argparse
import json
from pathlib import Path
import plistlib
import subprocess
import os
import signal
from time import monotonic

from src.common.watchlist_runtime import PATHS, physical, command as runtime_command
from src.common.batch_release import atomic_json
from src.market_facts.calendar import SessionCalendar, export_model_calendars
from src.research import etf_watchlist_daily as daily
from src.research import etf_watchlist_delivery as delivery

LABEL = "com.aksignal.etf-watchlist-daily"
RETRYABLE = {"SOURCE_NOT_READY", "TRANSIENT_NETWORK", "TEMPORARY_SOURCE", "INTERRUPTED", "DELIVERY_VERIFY"}


def poll(at, state, run):
    local = at.astimezone(daily.SHANGHAI)
    calendar = SessionCalendar.load(daily.CALENDAR)
    target = delivery.active_date(calendar, local)
    if target is None:
        return {"status": "WAITING"}
    root = state / "scheduler"
    day = str(target)
    PATHS.check_writer(state)
    directory = root / day
    physical(directory)
    with daily.lock_state(root):
        PATHS.check_writer(state)
        physical(directory)
        if not (root / "enabled.json").exists():
            atomic_json(root / "enabled.json", {"from": str(local.date()), "at": local.isoformat()})
        enabled = delivery.read(root / "enabled.json")["from"]
        version = daily.release_path(state)
        hold = delivery.read(state / "rollback.json")
        if hold:
            return {"status": "ROLLBACK_HOLD", "target": day}
        prior = delivery.read(root / "current.json")
        if version:
            record = delivery.read(delivery.evidence(state, version))
            if (record.get("trade_date") == day and record.get("delivery_status") == "DELIVERED"
                    and version.name == record.get("version")):
                try:
                    delivery.verify_published(state, version)
                    return {"status": "WAITING", "target": day}
                except (OSError, ValueError, KeyError):
                    pass
        if day >= enabled and local >= datetime.combine(target, delivery.ALERT, daily.SHANGHAI):
            alert = root / "alerts" / f"{day}.json"
            if not alert.exists():
                atomic_json(alert, {"target": day, "overdue_at": local.isoformat()})
        if delivery.open_reviews(state) and (not version or daily.current_date(version) < target):
            return {"status": "WAITING_REVIEW", "target": day}
        if prior.get("target") == day:
            if prior.get("failure_class") == "NON_RETRYABLE":
                return {"status": "RETRY_SKIPPED", "target": day}
            if prior.get("next_retry_at") and local < datetime.fromisoformat(prior["next_retry_at"]):
                return {"status": "WAITING", "target": day}
        slot = local.strftime("%H%M")
        receipt = directory / f"{local:%Y%m%d-%H%M%S}.json"
        result = {**PATHS.identity, "status": "RUNNING", "target": day, "slot": slot,
                  "attempted_at": local.isoformat(),
                  "scheduled_at": datetime.combine(target, delivery.OPEN, daily.SHANGHAI).isoformat()}
        physical(directory)
        atomic_json(receipt, result)
        atomic_json(root / "current.json", result)
        try:
            child = run(target)
            if PATHS.runtime and child.get("status") not in ("FAILED", "BUSY") and any(
                child.get(key) != value for key, value in PATHS.identity.items()
            ):
                child = invalid_child()
            result.update(child)
            result.update(PATHS.identity)
        except (OSError, subprocess.SubprocessError) as exc:
            result.update(status="FAILED", failure_class="INTERRUPTED", error=str(exc))
        result["finished_at"] = datetime.now(daily.SHANGHAI).isoformat()
        if day >= enabled and result.get("delivered_at"):
            completed = datetime.fromisoformat(result["delivered_at"])
            alert = root / "alerts" / f"{day}.json"
            deadline = datetime.combine(target, delivery.ALERT, daily.SHANGHAI)
            if completed > deadline and not alert.exists():
                atomic_json(alert, {"target": day, "overdue_at": deadline.isoformat(),
                                    "recovered_at": result["delivered_at"]})
        if result.get("failure_class") in RETRYABLE:
            minutes = 2 if result["failure_class"] == "DELIVERY_VERIFY" else 30
            result["next_retry_at"] = (local + timedelta(minutes=minutes)).isoformat()
        physical(directory)
        atomic_json(receipt, result)
        atomic_json(root / "current.json", result)
        return result


def invalid_child():
    return {"status": "FAILED", "failure_class": "NON_RETRYABLE",
            "error": "invalid child exit or runtime identity"}


def run_production(target):
    command = ["/usr/bin/make", "watchlist-daily", f"WATCHLIST_FLAGS=--date {target} --publish --scheduled"]
    if PATHS.runtime:
        command = runtime_command(PATHS.code, "src.research.etf_watchlist_daily",
                                  "--date", str(target), "--publish", "--scheduled")
    start = monotonic()
    with subprocess.Popen(command, cwd=PATHS.delivery, text=True, start_new_session=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        while True:
            try:
                stdout, stderr = process.communicate(timeout=30)
                break
            except subprocess.TimeoutExpired:
                current = datetime.now(daily.SHANGHAI)
                root = daily.STATE / "scheduler"
                atomic_json(root / "heartbeat.json", {"at": current.isoformat(), "target": str(target)})
                deadline = datetime.combine(target, delivery.ALERT, daily.SHANGHAI)
                alert = root / "alerts" / f"{target}.json"
                if current >= deadline and not alert.exists():
                    atomic_json(alert, {"target": str(target), "overdue_at": current.isoformat()})
                if monotonic() - start >= 3600:
                    os.killpg(process.pid, signal.SIGTERM)
                    try:
                        process.communicate(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                    return {"status": "FAILED", "failure_class": "INTERRUPTED",
                            "error": "scheduler timeout"}
    try:
        result = json.loads(stdout.strip().splitlines()[-1])
        if not isinstance(result, dict) or not result.get("status"):
            return invalid_child()
        if PATHS.runtime and result["status"] != "FAILED" and (
            process.returncode != 0 or any(result.get(k) != v for k, v in PATHS.identity.items())
        ):
            return invalid_child()
        if result.get("error", "").startswith("BlockingIOError"):
            return {"status": "BUSY"}
        return result
    except (IndexError, ValueError):
        return {"status": "FAILED", "failure_class": "INTERRUPTED",
                "error": (stderr or stdout)[-1000:]}


def render_agent(root):
    log = root / "data/sources/etf_adjusted/v1.1/watchlist_daily_750k/scheduler/agent.log"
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
    except BlockingIOError:
        return
    except (OSError, ValueError, KeyError) as exc:
        result = {"status": "FAILED", "target": str(at.date()),
                  "failure_class": "NON_RETRYABLE", "error": str(exc)}
    if result["status"] not in {"WAITING", "NON_TRADING_DAY", "ALREADY_ATTEMPTED", "WAITING_REVIEW", "RETRY_SKIPPED", "ROLLBACK_HOLD"}:
        print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
