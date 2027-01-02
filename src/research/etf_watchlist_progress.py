"""Read-only progress projection for the ETF watchlist (V2.2.1 catch-up + retry).

Reads only existing JSON evidence under the local state root.  Opening the Web
page never collects, mutates state, or switches a release.
"""
from __future__ import annotations

from datetime import date, datetime
import json
from pathlib import Path

from src.common.watchlist_runtime import STATE_PATH
from src.market_facts.calendar import SessionCalendar
from src.research import etf_watchlist_delivery as delivery
from src.research import etf_watchlist_schedule as schedule

SHANGHAI = delivery.SHANGHAI
PRODUCT_ID = "etf-volume-watch"
RETRYABLE = {"SOURCE_NOT_READY", "TRANSIENT_NETWORK", "TEMPORARY_SOURCE",
             "INTERRUPTED", "DELIVERY_VERIFY"}


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return {}


def _short_day(value) -> str | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)).strftime("%m/%d")
    except ValueError:
        return str(value)


def _short_time(value) -> str | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value)).astimezone(SHANGHAI).strftime("%m-%d %H:%M")
    except ValueError:
        return str(value)


def _receipts(state, target):
    directory = state / "scheduler" / str(target)
    result = []
    for path in sorted(directory.glob("*.json")):
        record = _read(path)
        if record.get("slot"):
            result.append(record)
    result.sort(key=lambda record: str(record.get("attempted_at") or ""))
    return result


def project(root, now: datetime) -> dict | None:
    """Project the current target's progress from scheduler/daily evidence."""
    root = Path(root)
    state = root / STATE_PATH
    calendar_path = root / "config/market_calendars/XSHG.json"
    if not calendar_path.is_file():
        return None
    try:
        calendar = SessionCalendar.load(calendar_path)
        local = now.astimezone(SHANGHAI)
        target = delivery.active_date(calendar, local)
    except (OSError, ValueError):
        return None
    release = _read(state / "latest" / "release.json")
    data_date = release.get("trade_date") if release.get("status") == "ACCEPTED" else None
    verified = False
    if (state / "latest").is_symlink():
        try:
            version = (state / "latest").resolve(strict=True)
            delivery.verify_published(state, version)
            verified = True
        except (OSError, ValueError, KeyError):
            verified = False
    if target is None:
        return {
            "target_trade_date": None, "data_trade_date": data_date,
            "phase": "WAITING_OPEN", "label": (
                f"正式数据 {_short_day(data_date) or '—'} · 等待首轮"
            ),
            "probe": None, "tencent_official_checked": False,
            "earliest_retry_at": None, "next_check_at": None,
            "manual_required": False, "attempted_slots": [],
            "last_attempt_at": None, "last_failure_class": None,
            "last_failure_reason": None,
        }
    day = str(target)
    last_run = _read(state / "last_run.json")
    last_run = last_run if last_run.get("target") == day else {}
    progress = _read(state / "progress.json")
    progress = progress if progress.get("target") == day else {}
    receipts = _receipts(state, day)
    raw_pending = _read(state / "scheduler/pending.json")
    pending = raw_pending if raw_pending.get("target") == day else {}
    latest = receipts[-1] if receipts else {}
    attempted = sorted({record["slot"] for record in receipts if record.get("slot")})
    attempt = last_run.get("attempt") or {}
    stages = [step.get("stage") for step in attempt.get("stages") or []
              if isinstance(step, dict)]
    probe = last_run.get("probe") or progress.get("probe")
    probe_wait = last_run.get("failure_reason") == "SINA_PROBE_WAIT"
    tencent_official_checked = bool(
        "tencent" in stages and "official" in stages and not probe_wait
    )
    delivered = bool(data_date == day and verified)
    failure_class = latest.get("failure_class") or last_run.get("failure_class")
    earliest_retry = latest.get("next_retry_at") or pending.get("next_retry_at")
    run_status = latest.get("status") or last_run.get("status")
    next_check = None
    manual = False
    current_slot = schedule.slot_at(calendar, local)
    opening = current_slot is not None and current_slot.name == schedule.OPEN and not attempted
    if delivered:
        phase = "DELIVERED"
    elif (_read(state / "rollback.json") or delivery.open_reviews(state)
          or (raw_pending and raw_pending.get("target") != day and not opening)
          or failure_class == "NON_RETRYABLE"
          or (attempted and set(attempted) == {"manual"})):
        phase = "MANUAL_REQUIRED"
        manual = True
    elif not attempted:
        phase = "WAITING_FIRST"
        blocked = schedule.has_target_evidence(
            state, day, pending=pending, current=_read(state / "scheduler/current.json"),
            last_run=last_run,
        )
        upcoming = None if blocked else schedule.next_slot(
            calendar, target, after=local, include_current=True,
        )
        if upcoming:
            next_check = upcoming.scheduled_at.isoformat()
        else:
            phase = "MANUAL_REQUIRED"
            manual = True
    elif probe_wait:
        phase = "WAITING_SOURCE"
    elif failure_class in RETRYABLE or run_status == "BUSY":
        phase = "RETRY_WAITING"
    else:
        phase = "SETTLING"

    if not delivered and not manual:
        candidate = pending.get("next_check_at")
        try:
            if candidate and datetime.fromisoformat(candidate) > local:
                next_check = candidate
        except ValueError:
            next_check = None
        if next_check is None and (failure_class in RETRYABLE
                                   or run_status == "BUSY"):
            retry_at = None
            if earliest_retry:
                try:
                    retry_at = datetime.fromisoformat(earliest_retry)
                except ValueError:
                    retry_at = None
            upcoming = schedule.next_slot(
                calendar, target, after=local, not_before=retry_at,
                attempted=set(attempted), include_current=True,
            )
            if upcoming:
                next_check = upcoming.scheduled_at.isoformat()
            else:
                phase = "MANUAL_REQUIRED"
                manual = True
        elif next_check is None and phase == "WAITING_SOURCE":
            # A probe wait has no extra target and is retried by the next
            # deterministic slot after an automatic attempt in any slot.
            upcoming = schedule.next_slot(calendar, target, after=local,
                                          not_before=(datetime.fromisoformat(earliest_retry)
                                                      if earliest_retry else None),
                                          attempted=set(attempted), include_current=True)
            if upcoming:
                next_check = upcoming.scheduled_at.isoformat()
            elif not attempted:
                phase = "MANUAL_REQUIRED"
                manual = True
    if not delivered and next_check is None and not manual:
        # A retryable failure with no remaining DSH slot is an operator task.
        if failure_class in RETRYABLE or probe_wait or phase == "RETRY_WAITING":
            phase = "MANUAL_REQUIRED"
            manual = True
    if delivered:
        next_check = None
        manual = False
    if probe:
        label_probe = probe.get("label") or (
            f"新浪抽查 {probe.get('ready', 0)}/{probe.get('sample_size', 0)}"
        )
        probe = {"ready": probe.get("ready", 0),
                 "total": probe.get("sample_size", probe.get("total", 0)),
                 "label": label_probe}
    return {
        "target_trade_date": day,
        "data_trade_date": data_date,
        "phase": phase,
        "label": "",
        "probe": probe,
        "tencent_official_checked": tencent_official_checked,
        "earliest_retry_at": earliest_retry,
        "next_check_at": next_check,
        "manual_required": manual,
        "attempted_slots": attempted,
        "last_attempt_at": latest.get("finished_at") or last_run.get("finished_at"),
        "last_failure_class": failure_class,
        "last_failure_reason": last_run.get("failure_reason"),
    }


def label(view: dict | None) -> str | None:
    """One-line catalog label: formal date, target, probe, next action."""
    if not view:
        return None
    parts = [f"正式数据 {_short_day(view.get('data_trade_date')) or '—'}"]
    if view.get("target_trade_date"):
        parts.append(f"目标 {_short_day(view['target_trade_date'])}")
    if view.get("probe"):
        parts.append(str(view["probe"].get("label", "")))
    if view.get("target_trade_date") and not view.get("tencent_official_checked"):
        if view.get("phase") != "DELIVERED":
            parts.append("腾讯及公告尚未检查")
    if view.get("phase") == "DELIVERED":
        parts.append("已交付")
    elif view.get("next_check_at"):
        parts.append(f"下次检查 {_short_time(view['next_check_at'])}")
    elif view.get("manual_required"):
        parts.append("待人工处理")
    return " · ".join(part for part in parts if part)
