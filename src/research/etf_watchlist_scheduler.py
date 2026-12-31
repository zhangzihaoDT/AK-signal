"""Deterministic DSH catch-up and bounded publication retries in Shanghai time."""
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
from uuid import uuid4

from src.common.watchlist_runtime import PATHS, physical, command as runtime_command
from src.common.batch_release import atomic_json
from src.market_facts.calendar import SessionCalendar, export_model_calendars
from src.research import etf_watchlist_daily as daily
from src.research import etf_watchlist_delivery as delivery
from src.research import etf_watchlist_schedule as schedule

LABEL = "com.aksignal.etf-watchlist-daily"
RETRYABLE = {"SOURCE_NOT_READY", "TRANSIENT_NETWORK", "TEMPORARY_SOURCE", "INTERRUPTED", "DELIVERY_VERIFY"}


def _receipts(state, target):
    directory = state / "scheduler" / str(target)
    records = []
    for path in sorted(directory.glob("*.json")):
        try:
            record = delivery.read(path)
        except (OSError, ValueError):
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def _attempted_slots(state, target):
    return {record["slot"] for record in _receipts(state, target) if record.get("slot")}


def _retry_count(state, target):
    return sum(1 for record in _receipts(state, target)
               if record.get("slot") in schedule.RETRY_SLOTS
               and record.get("attempt_kind") != "INITIAL")


def _initial_started(state, target):
    """An automatic attempt may start in any slot; manual runs never qualify."""
    if set(schedule.AUTO_SLOTS) & _attempted_slots(state, target):
        return True
    for path in sorted((state / "runs" / str(target)).glob("*.json")):
        try:
            record = delivery.read(path)
        except (OSError, ValueError):
            continue
        attempt = record.get("attempt") or {}
        if (record.get("target") == str(target) and attempt.get("scheduled")
                and not attempt.get("manual")):
            return True
    return False


def _latest_attempt(state, target):
    records = [record for record in _receipts(state, target) if record.get("slot")]
    return max(records, key=lambda record: str(record.get("attempted_at") or ""), default={})


def poll(at, state, run, *, manual_target=None):
    local = at.astimezone(daily.SHANGHAI)
    calendar = SessionCalendar.load(daily.CALENDAR)
    manual = manual_target is not None
    if manual:
        try:
            target = (manual_target if isinstance(manual_target, date)
                      else date.fromisoformat(str(manual_target)))
        except ValueError:
            return {"status": "INVALID_TARGET", "manual": True}
        if (target not in calendar.days or not calendar.start <= target <= calendar.end
                or target > local.date()):
            return {"status": "INVALID_TARGET", "target": str(target), "manual": True}
    else:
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
        if manual:
            slot = schedule.Slot("manual", target, local, local, "MANUAL")
        else:
            slot = schedule.slot_at(calendar, local)
            if slot is None:
                return {"status": "WAITING", "target": day,
                        "reason": "OUTSIDE_SCHEDULED_WINDOW"}
            if str(slot.target) != day:
                return {"status": "TARGET_MISMATCH", "target": day, "slot": slot.name,
                        "reason": "scheduled target differs from active date"}
        if not (root / "enabled.json").exists():
            atomic_json(root / "enabled.json", {
                "from": str(local.date()) if manual else day, "at": local.isoformat(),
            })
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
        attempted = _attempted_slots(state, day)
        pending = delivery.read(root / "pending.json")
        initial = not _initial_started(state, day)
        if not manual:
            if slot.name in attempted:
                return {"status": "ALREADY_ATTEMPTED", "target": day, "slot": slot.name}
            if slot.kind != "OPEN":
                if pending and pending.get("target") != day:
                    return {"status": "TARGET_MISMATCH", "target": day, "slot": slot.name}
                if initial and (
                    pending or (prior and prior.get("target") == day)
                    or any(directory.glob("*.json"))
                    or any((state / "runs" / day).glob("*.json"))
                ):
                    # Catch up only a never-started target. Manual-only or
                    # incomplete evidence cannot authorize automatic retries.
                    return {"status": "NO_INITIAL_ATTEMPT", "target": day, "slot": slot.name}
            if not initial:
                # A different day's manual run may own current.json. Recover only
                # this target's receipt, while still requiring its pending binding.
                if (prior.get("manual") and prior.get("target") != day
                        and pending.get("target") == day):
                    prior = _latest_attempt(state, day)
                if (prior.get("target") != day or not prior.get("slot")
                        or pending.get("target") != day):
                    return {"status": "TARGET_MISMATCH", "target": day, "slot": slot.name}
                if _retry_count(state, day) >= schedule.MAX_RETRIES:
                    return {"status": "RETRY_LIMIT", "target": day, "slot": slot.name}
                if prior.get("status") not in {"RUNNING", "BUSY"}:
                    if prior.get("failure_class") not in RETRYABLE:
                        return {"status": "RETRY_SKIPPED", "target": day, "slot": slot.name}
                    retry_at = prior.get("next_retry_at")
                    if retry_at and local < datetime.fromisoformat(retry_at):
                        return {"status": "WAITING", "target": day, "slot": slot.name}
        receipt = directory / (
            f"{local:%Y%m%d-%H%M%S}-manual-{uuid4().hex[:8]}.json"
            if manual else f"{local:%Y%m%d-%H%M%S}.json"
        )
        result = {**PATHS.identity, "status": "RUNNING", "target": day, "slot": slot.name,
                  "attempt_kind": "MANUAL" if manual else ("INITIAL" if initial else "RETRY"),
                  "attempted_at": local.isoformat(),
                  "scheduled_at": slot.scheduled_at.isoformat()}
        if manual:
            result["manual"] = True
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
            deadline = datetime.combine(slot.target, delivery.ALERT, daily.SHANGHAI)
            if completed > deadline and not alert.exists():
                atomic_json(alert, {"target": day, "overdue_at": deadline.isoformat(),
                                    "recovered_at": result["delivered_at"]})
        if result.get("failure_class") in RETRYABLE:
            minutes = 2 if result["failure_class"] == "DELIVERY_VERIFY" else 30
            retry_at = (slot.scheduled_at if not manual else local) + timedelta(minutes=minutes)
            retry_after = result.get("retry_after_seconds") or 0
            if retry_after:
                retry_at = max(retry_at, local + timedelta(seconds=retry_after))
            result["next_retry_at"] = retry_at.isoformat()
            upcoming = schedule.next_slot(
                calendar, slot.target, after=local, not_before=retry_at,
                attempted=attempted | {slot.name},
            )
            result["next_check_at"] = upcoming.scheduled_at.isoformat() if upcoming else None
            if upcoming is None:
                result["manual_required"] = True
        elif result.get("status") == "BUSY":
            upcoming = schedule.next_slot(calendar, slot.target, after=local,
                                          attempted=attempted | {slot.name})
            result["next_check_at"] = upcoming.scheduled_at.isoformat() if upcoming else None
            if upcoming is None:
                result["manual_required"] = True
        elif not result.get("delivered_at"):
            result["next_check_at"] = None
            result["manual_required"] = True
        # A one-off manual run cannot stand in for an automatic initial attempt.
        if (manual and not result.get("delivered_at")
                and result.get("delivery_status") != "DELIVERED"
                and not _initial_started(state, day)):
            result["next_check_at"] = None
            result["manual_required"] = True
        pending_path = root / "pending.json"
        pending = delivery.read(pending_path)
        if result.get("delivered_at") or result.get("delivery_status") == "DELIVERED":
            if not manual or pending.get("target") == day:
                pending_path.unlink(missing_ok=True)
        elif not (manual and pending.get("target") not in (None, day)):
            same_target = pending.get("target") == day
            atomic_json(pending_path, {
                "target": day,
                "first_seen": pending.get("first_seen") if same_target else local.isoformat(),
                "last_attempt_at": result["finished_at"],
                "failure_class": result.get("failure_class"),
                "failure_reason": result.get("failure_reason"),
                "attempted_slots": sorted(attempted | {slot.name}),
                "next_retry_at": result.get("next_retry_at"),
                "next_check_at": result.get("next_check_at"),
                "manual_required": bool(result.get("manual_required")
                                        or result.get("failure_class") == "NON_RETRYABLE"),
            })
        physical(directory)
        atomic_json(receipt, result)
        atomic_json(root / "current.json", result)
        return result


def invalid_child():
    return {"status": "FAILED", "failure_class": "NON_RETRYABLE",
            "error": "invalid child exit or runtime identity"}


def run_production(target, manual=False):
    flags = "--date {} --publish --scheduled{}".format(
        target, " --manual" if manual else "",
    )
    command = ["/usr/bin/make", "watchlist-daily", f"WATCHLIST_FLAGS={flags}"]
    if PATHS.runtime:
        command = runtime_command(PATHS.code, "src.research.etf_watchlist_daily",
                                  "--date", str(target), "--publish", "--scheduled",
                                  *(["--manual"] if manual else []))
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
    parser.add_argument("--manual", action="store_true",
                        help="explicit one-off manual rerun outside the fixed DSH windows")
    parser.add_argument("--date", dest="manual_date", type=date.fromisoformat,
                        help="target trade date for --manual")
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
    if args.manual and args.manual_date is None:
        parser.error("--manual requires --date")
    if args.manual_date is not None and not args.manual:
        parser.error("--date requires --manual")
    runner = ((lambda target: run_production(target, manual=True))
              if args.manual else run_production)
    try:
        result = poll(at, daily.STATE, runner, manual_target=args.manual_date)
    except BlockingIOError:
        return
    except (OSError, ValueError, KeyError) as exc:
        result = {"status": "FAILED", "target": str(at.date()),
                  "failure_class": "NON_RETRYABLE", "error": str(exc)}
    if result["status"] not in {
        "WAITING", "NON_TRADING_DAY", "ALREADY_ATTEMPTED", "WAITING_REVIEW",
        "RETRY_SKIPPED", "ROLLBACK_HOLD", "NO_INITIAL_ATTEMPT", "TARGET_MISMATCH",
        "RETRY_LIMIT",
    }:
        print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
