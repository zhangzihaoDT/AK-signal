"""Offline governance of the three bounded calendars. Staging never activates files."""

import argparse
from datetime import date, datetime, timedelta
import hashlib
import json
import re
from pathlib import Path

from src.common.trading_calendar import SHANGHAI, default_calendar
from src.market_facts.calendar import SessionCalendar

ROOT = Path(__file__).resolve().parents[2]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def hk_schedule(review):
    year = review["year"]
    start = date(year, 1, 1)
    weekdays = {
        str(start + timedelta(days=i))
        for i in range((date(year + 1, 1, 1) - start).days)
        if (start + timedelta(days=i)).weekday() < 5
    }
    holidays, half = map(set, (review["holidays"], review["half_days"]))
    if (
        review["exchange"] != "XHKG"
        or not review["url"].startswith("https://www.hkex.com.hk/")
        or not holidays
        or not holidays <= weekdays
        or not half <= weekdays - holidays
        or len(holidays) != len(review["holidays"])
        or len(half) != len(review["half_days"])
    ):
        raise ValueError("invalid HKEX review")
    return {
        day: day + ("T04:00:00+00:00" if day in half else "T08:00:00+00:00")
        for day in sorted(weekdays - holidays)
    }


def review_for(root, year):
    review = json.loads((root / f"config/calendar_reviews/XHKG-{year}.json").read_text())
    if (
        not isinstance(review, dict)
        or type(review.get("year")) is not int
        or review["year"] != year
    ):
        raise ValueError("review year mismatch")
    for key in ("pdf_sha256", "previous_sha256"):
        value = review.get(key)
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
            raise ValueError(f"invalid {key}")
    published = review.get("published")
    if not isinstance(published, str) or date.fromisoformat(published).isoformat() != published:
        raise ValueError("invalid publication date")
    reference = review.get("reference")
    match = (
        re.fullmatch(r"CT/([0-9]{3})/([0-9]{2})", reference) if isinstance(reference, str) else None
    )
    url = review.get("url")
    if (
        not match
        or match[2] != published[2:4]
        or int(published[:4]) > year
        or not isinstance(url, str)
        or not url.startswith("https://www.hkex.com.hk/-/media/")
        or not url.endswith(f"/SEHK/{published[:4]}/cc_SEHK_CT_{match[1]}_{published[:4]}.pdf")
    ):
        raise ValueError("invalid HKEX circular reference or URL")
    if not all(isinstance(review.get(k), list) for k in ("holidays", "half_days")):
        raise ValueError("invalid HKEX date lists")
    return review


def stage_hk(root, year, output):
    if not str(output).strip() or Path(output) == Path("."):
        raise ValueError("use an isolated staging directory")
    output = Path(output).resolve()
    root = root.resolve()
    if output.is_relative_to(root) or root.is_relative_to(output) or output == Path.cwd().resolve():
        raise ValueError("use an isolated staging directory outside the repository")
    import exchange_calendars as xcals

    source = root / "config/market_calendars/XHKG.json"
    prior = SessionCalendar.load(source)
    if prior.exchange != "XHKG" or prior.end != date(year - 1, 12, 31):
        raise ValueError("only the immediately following year can be staged")
    review = review_for(root, year)
    if prior.digest != review["previous_sha256"]:
        raise ValueError("unreviewed prior calendar")
    closes = hk_schedule(review)
    model = xcals.get_calendar("XHKG", start=f"{year}-01-01", end=f"{year}-12-31")
    actual = {str(day.date()): model.session_close(day).isoformat() for day in model.sessions}
    if actual != closes:
        raise ValueError("HKEX review and rule model disagree")
    raw = json.loads(source.read_text())
    raw.pop("sha256")
    raw["end"] = f"{year}-12-31"
    raw["sessions"].extend(closes)
    raw["closes"].update(closes)
    raw.setdefault("annual_reviews", {})[str(year)] = {
        "review_sha256": digest(review),
        "model": xcals.__version__,
        "prior_version": prior.version,
    }
    raw["version"] = f"exchange_calendars:{xcals.__version__}:XHKG:{year}"
    raw["sha256"] = digest(raw)
    output.mkdir(parents=True, exist_ok=True)
    path = output / "XHKG.json"
    with path.open("x") as file:
        json.dump(raw, file, indent=2)
    check_hk(root, path, SessionCalendar.load(path))
    return raw["sha256"]


def check_hk(root, path, calendar):
    raw = json.loads(path.read_text())
    raw.pop("sha256")
    if calendar.end != date(calendar.end.year, 12, 31) or calendar.end.year < 2027:
        raise ValueError("missing accepted HK year")
    for year in range(calendar.end.year, 2026, -1):
        review = review_for(root, year)
        metadata = raw["annual_reviews"].pop(str(year))
        if metadata["review_sha256"] != digest(review):
            raise ValueError("review hash mismatch")
        if {d: v for d, v in raw["closes"].items() if d.startswith(str(year))} != hk_schedule(
            review
        ):
            raise ValueError("HK sessions or closes differ from review")
        raw["sessions"] = [d for d in raw["sessions"] if not d.startswith(str(year))]
        raw["closes"] = {d: v for d, v in raw["closes"].items() if not d.startswith(str(year))}
        raw.update(end=f"{year - 1}-12-31", version=metadata["prior_version"])
        if not raw["annual_reviews"]:
            del raw["annual_reviews"]
        if digest(raw) != review["previous_sha256"]:
            raise ValueError("prior HK calendar changed")


def audit(root, today):
    rows = {}
    loaded = {}
    for name in ("SSE_A", "XSHG", "XHKG"):
        try:
            path = root / f"config/market_calendars/{name}.json"
            c = default_calendar(root) if name == "SSE_A" else SessionCalendar.load(path)
            if name != "SSE_A" and c.exchange != name:
                raise ValueError("exchange mismatch")
            if name == "XHKG":
                check_hk(root, path, c)
            loaded[name] = c
            remaining = (c.end - today).days
            status = (
                "EXPIRED"
                if remaining < 0
                else "NOT_STARTED"
                if today < c.start
                else "EXPIRING"
                if remaining <= 30
                else "OK"
            )
            rows[name] = dict(
                status=status,
                start=str(c.start),
                end=str(c.end),
                days_remaining=remaining,
                sha256=c.digest,
            )
        except (ValueError, KeyError, TypeError, OSError, AttributeError, IndexError) as error:
            rows[name] = dict(status="INVALID", error=str(error))
    if {"SSE_A", "XSHG"} <= loaded.keys():
        a, b = loaded["SSE_A"], loaded["XSHG"]
        start, end = max(a.start, b.start), min(a.end, b.end)
        if (
            a.end != b.end
            or start > end
            or any(start <= d <= end for d in set(a.days) ^ set(b.days))
        ):
            rows["CN_consistency"] = dict(status="INVALID", error="coverage or sessions differ")
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--as-of", type=date.fromisoformat, default=datetime.now(SHANGHAI).date())
    parser.add_argument("--stage-hk", type=int)
    parser.add_argument("--output")
    args = parser.parse_args()
    if args.stage_hk is not None:
        if not args.output or not args.output.strip():
            parser.error("--output required")
        print(stage_hk(ROOT, args.stage_hk, args.output))
        return
    rows = audit(ROOT, args.as_of)
    print(json.dumps({"as_of": str(args.as_of), "calendars": rows}, indent=2, ensure_ascii=False))
    if any(r["status"] not in ("OK", "EXPIRING") for r in rows.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
