"""Deterministic Shanghai-time wake-up slots for one watchlist target.

DSH owns the actual delivery of each slot.  This module only maps local time to
the one target and slot it may process; no timer or resident worker is started.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")
LATE_WINDOW = timedelta(minutes=10)
OPEN = "2030"
RETRY_SLOTS = ("2105", "2135", "2230", "0840")
AUTO_SLOTS = (OPEN, *RETRY_SLOTS)
MAX_RETRIES = len(RETRY_SLOTS)

# (slot name, hour, minute, day offset, kind)
_DEFINITIONS = (
    (OPEN, 20, 30, 0, "OPEN"),
    ("2105", 21, 5, 0, "RETRY"),
    ("2135", 21, 35, 0, "RETRY"),
    ("2230", 22, 30, 0, "RETRY"),
    ("0840", 8, 40, 1, "MORNING"),
)


@dataclass(frozen=True)
class Slot:
    name: str
    target: date
    scheduled_at: datetime
    deadline: datetime
    kind: str


def _at(day: date, hour: int, minute: int) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=SHANGHAI)


def slots_for(calendar, target: date) -> tuple[Slot, ...]:
    """All slots for a trading-day target, including next natural morning."""
    if target not in calendar.days:
        return ()
    result = []
    for name, hour, minute, offset, kind in _DEFINITIONS:
        scheduled = _at(target + timedelta(days=offset), hour, minute)
        result.append(Slot(name, target, scheduled, scheduled + LATE_WINDOW, kind))
    return tuple(result)


def slot_at(calendar, at: datetime) -> Slot | None:
    """The single slot whose allowed late window contains ``at``."""
    local = at.astimezone(SHANGHAI)
    for target in (local.date() - timedelta(days=1), local.date()):
        if target not in calendar.days:
            continue
        for slot in slots_for(calendar, target):
            if slot.scheduled_at <= local <= slot.deadline:
                return slot
    return None


def next_slot(calendar, target: date, after: datetime, *,
              not_before: datetime | None = None, attempted=(),
              include_current: bool = False) -> Slot | None:
    """First eligible slot after ``after`` and the retry cooldown.

    Read-only progress may include the current unexpired window. Scheduling
    receipts retain the default strictly-future semantics.
    """
    local_after = after.astimezone(SHANGHAI)
    floor = max(local_after, not_before.astimezone(SHANGHAI)) if not_before else local_after
    for slot in slots_for(calendar, target):
        if slot.name in attempted:
            continue
        if include_current and slot.scheduled_at <= floor <= slot.deadline:
            return slot
        if slot.scheduled_at > local_after and slot.scheduled_at >= floor:
            return slot
    return None
