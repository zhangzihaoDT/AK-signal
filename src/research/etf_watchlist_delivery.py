"""Delivery evidence for the single active ETF observation date."""
from datetime import date, datetime, time
from hashlib import sha256
import json
from zoneinfo import ZoneInfo

from dashboards import update_catalog
from src.common.batch_release import atomic_json
from src.common.watchlist_runtime import PATHS, STATE_PATH, physical

SHANGHAI = ZoneInfo("Asia/Shanghai")
OPEN = time(20, 30)
DUE = time(21, 45)
ALERT = time(22, 30)


def timestamp():
    return datetime.now(SHANGHAI).isoformat()


def active_date(calendar, clock):
    local = clock.astimezone(SHANGHAI)
    if not calendar.start <= local.date() <= calendar.end:
        raise ValueError("Trading calendar outside coverage")
    return max((day for day in calendar.days
                if datetime.combine(day, OPEN, SHANGHAI) <= local
                and datetime.fromisoformat(calendar.closes[str(day)]) <= local), default=None)


def read(path):
    return json.loads(path.read_text()) if path.is_file() else {}


def evidence(state, version):
    return state / "delivery" / f"{version.name}.json"


def complete(state, version, switched=False):
    PATHS.check_writer(state)
    physical(update_catalog.CATALOG.parent)
    if (state != update_catalog.CATALOG.parent.parent / STATE_PATH
            or version.parent != state / "versions"):
        raise ValueError("watchlist delivery and catalog roots differ")
    physical(version)
    with update_catalog.catalog_lock():
        return _complete_locked(state, version, switched)


def _complete_locked(state, version, switched):
    receipt = read(version / "release.json")
    target = receipt["trade_date"]
    deadline = datetime.combine(date.fromisoformat(target), DUE, SHANGHAI)
    path = evidence(state, version)
    record = read(path)
    if switched:
        record.update(version=version.name, trade_date=target)
        record.setdefault("published_at", timestamp())
        record["published_late"] = datetime.fromisoformat(record["published_at"]) > deadline
        atomic_json(path, record)
    try:
        checks = update_catalog.verify_locked(version)
    except (OSError, ValueError, KeyError):
        checks = update_catalog.refresh_locked(version)
    record.update(checks, trade_date=target, version=version.name, verified_at=timestamp())
    record.setdefault("catalog_synced_at", record["verified_at"])
    enabled = read(state / "scheduler/enabled.json").get("from")
    if enabled and target < enabled:
        record.update(timing="UNKNOWN_BEFORE_ENABLEMENT", catalog_synced_at=None, delivered_at=None,
                      delivered_late=None, late_seconds=None)
    elif not record.get("delivered_at"):
        record["delivered_at"] = record["verified_at"]
        delay = datetime.fromisoformat(record["delivered_at"]) - deadline
        record.update(delivered_late=delay.total_seconds() > 0,
                      late_seconds=max(0, delay.total_seconds()))
    record["delivery_status"] = "DELIVERED"
    atomic_json(path, record)
    return record


def health(state, version, calendar, clock):
    target = active_date(calendar, clock)
    record = read(evidence(state, version)) if version else {}
    audit = read(version / "price_basis_audit.json") if version else {}
    synced = False
    if version:
        try:
            update_catalog.verify_etf(version)
            synced = True
        except (OSError, ValueError, KeyError):
            pass
    records = [read(path) for path in (state / "delivery").glob("*.json")]
    delivered = {item["trade_date"] for item in records if item.get("delivery_status") == "DELIVERED"}
    enabled = read(state / "scheduler/enabled.json").get("from")
    missed = [str(day) for day in calendar.days if enabled and target and
              enabled <= str(day) < str(target) and str(day) not in delivered]
    current = bool(target and synced and record.get("trade_date") == str(target)
                   and record.get("delivery_status") == "DELIVERED")
    due = [str(day) for day in calendar.days if enabled and enabled <= str(day)
           and datetime.combine(day, DUE, SHANGHAI) <= clock]
    on_time = {row["trade_date"] for row in records if row.get("delivered_late") is False}
    return {"due_count": len(due), "on_time_count": len(on_time.intersection(due)),
            "on_time_rate": len(on_time.intersection(due)) / len(due) if due else None,
            "open_price_reviews": [item["id"] for item in open_reviews(state)],
            "active_trade_date": str(target) if target else None,
            "delivery": record, "catalog_synced": synced, "current_delivered": current,
            "overdue": bool(target and not current and clock > datetime.combine(target, DUE, SHANGHAI)),
            "quality": audit.get("status"), "anchor_matches": audit.get("anchor_matches"),
            "hpr_quality": audit.get("hpr_quality"), "missed_dates": missed,
            "scheduler": read(state / "scheduler/current.json"),
            "last_attempt": read(state / "progress.json"),
            "worker_heartbeat": read(state / "scheduler/heartbeat.json"),
            "deadline_alert": read(state / "scheduler/alerts" / f"{target}.json"),
            "rollback_hold": read(state / "rollback.json")}


def open_reviews(state):
    return [issue for path in sorted((state / "issues").glob("*.json"))
            if (issue := read(path)).get("status") == "OPEN" and issue.get("changes")]


def check_revisions(state, parent, prior, observed, overlap, digest, review=None, replay=False):
    """Bind the review to the exact source ledger and old and new prices."""
    changes = []
    for symbol, prices in prior.items():
        for day in overlap:
            if day < min(prices):
                continue
            old, new = prices.get(day), observed[symbol].get(day)
            if old != new:
                changes.append({"symbol": symbol, "day": day, "old": str(old), "new": str(new)})
    if not changes:
        if review:
            raise ValueError("price review supplied without a revision")
        return
    data = {"parent": parent.name, "changes": changes, "ledger_sha256": digest}
    key = sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    path = state / "issues" / f"{key}.json"
    if not replay and not path.exists():
        atomic_json(path, dict(data, id=key, status="OPEN", detected_at=timestamp()))
    if (not review or review.get("id") != key or not review.get("reviewer")
            or not review.get("reason") or review.get("decision") != "ACCEPT"):
        raise ValueError(f"historical raw price revision requires review: {key}")
    for change in changes:
        symbol, day = change["symbol"], change["day"]
        if change["new"] == "None" or change["old"] == "None":
            raise ValueError("missing or added historical bars require suspension review")
        prior[symbol][day] = observed[symbol][day]
