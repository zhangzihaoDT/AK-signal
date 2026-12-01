"""Replay frozen official disclosures before accepting watchlist prices."""
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
import re


def checked_archive(root, relative, digest):
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f"evidence outside archive: {relative}")
    if not path.is_file() or sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"missing evidence or SHA-256 mismatch: {relative}")
    return path


class DisclosureArchive:
    """Adapter for replaying the live index validators without network access."""

    def __init__(self, root, ledger, *, workspace=None):
        self.root = root
        self.ledger = ledger
        self.workspace = workspace or root
        self.documents = {
            row["url"]: row for attempts in ledger.values() for row in attempts
            if row.get("status") == "OK" and row.get("data") is None
        }

    def fetch(self, out, session, ledger, key, method, url, *, data, **kwargs):
        attempts = self.ledger.get(key, [])
        if not attempts:
            raise ValueError(f"missing official disclosure request: {key}")
        row = attempts[-1]
        if (row.get("status") != "OK" or row.get("http_status") != 200
                or row.get("url") != url or row.get("data") != data):
            raise ValueError(f"official disclosure request mismatch: {key}")
        checked_archive(self.root, row["response"], row["sha256"])
        return row

    def check_document(self, candidate, reused):
        if reused is not None:
            for key in ("document", "sha256", "text_path", "text_sha256"):
                if candidate.get(key) != reused.get(key):
                    raise ValueError(f"reused evidence mismatch: {candidate['url']}")
        else:
            record = self.documents.get(candidate["url"])
            if (record is None or record.get("http_status") != 200
                    or record["sha256"] != candidate.get("sha256")):
                raise ValueError(f"announcement response missing: {candidate['url']}")
            document = checked_archive(self.root, record["response"], record["sha256"])
            if document != Path(candidate["document"]).resolve():
                raise ValueError(f"announcement document path mismatch: {candidate['url']}")
            if Path(candidate["text_path"]).resolve() != document.with_suffix(document.suffix + ".txt"):
                raise ValueError(f"announcement text path mismatch: {candidate['url']}")
        if candidate.get("text_path"):
            checked_archive(self.workspace, candidate["text_path"], candidate["text_sha256"])
        elif reused is None:
            raise ValueError(f"announcement text missing: {candidate['url']}")


def disclosure_window(record, watchlist, target):
    start = max(date.fromisoformat(record["listing_date"]),
                date.fromisoformat(watchlist["window_start"]))
    if watchlist["as_of"] != target or start > date.fromisoformat(target):
        raise ValueError("watchlist listing, price window or anchor mismatch")
    return start.isoformat(), (start - timedelta(days=90)).isoformat()


def require_ledger_match(saved_events, saved_coverage, events, coverage):
    if saved_events != events:
        raise ValueError("corporate action event ledger differs from archived evidence")
    if saved_coverage != coverage or any(not row["history_complete"] for row in coverage):
        raise ValueError("corporate action coverage differs from archived evidence or is incomplete")


_DATE = r"(20\d{2})年(\d{1,2})月(\d{1,2})日"
_FULL_DAY = re.compile(
    _DATE + r"(?:的)?(?:当天|当日)?(?:开市(?:起)?|开盘(?:起)?)"
    r"(?:起)?(?:开始)?停牌(?:至|直至)(?:当日|当天)?(?:收市|收盘)"
)
_PARTIAL = re.compile(r"(?:复牌|恢复交易)|\d{1,2}[:：]\d{2}")
_RESUME_AT = re.compile(
    _DATE + r"(?:[（(][^()（）]*[)）])?(?:开市|开盘|\d{1,2}[:：]\d{2})"
    r"起?(?:复牌|恢复交易)"
)


_RESUME = re.compile(
    _DATE + r"(?:开市|开盘)起停牌[，,]并将(?:自|于)" + _DATE
    + r"(开市|开盘|\d{1,2}[:：]\d{2})起?复牌"
)


def suspension_fact(text, code, *, corroborating_text=None):
    """Recognize an explicit whole session or a proven later resumption."""
    compact = re.sub(r"\s+", "", text)
    identities = set(re.findall(
        r"(?:基金代码|产品代码|证券代码|交易代码|基金主代码|代码)[:：]?(\d{6})(?!\d)",
        compact,
    ))
    if not identities and corroborating_text:
        # The verified issuer index binds both documents to the same code.
        # The prior original must also state the code and the same start day.
        match = _RESUME.search(compact)
        prior = re.sub(r"\s+", "", corroborating_text)
        if match and any(
            date(*map(int, occurrence.groups())) == date(*map(int, match.groups()[:3]))
            for occurrence in re.finditer(_DATE + r"\)?(?:开市|开盘)起", prior.replace("）", ")"))
        ):
            identities = set(re.findall(r"代码[:：]?(\d{6})(?!\d)", prior))
    if identities != {code}:
        return None
    matches = list(_FULL_DAY.finditer(compact))
    if len(matches) == 1:
        match = matches[0]
        remainder = re.split(r"[。；]", compact[match.end():], maxsplit=1)[0]
        day = date(*map(int, match.groups()))
        same_day_resume = any(date(*map(int, item.groups())) == day
                              for item in _RESUME_AT.finditer(compact))
        if not _PARTIAL.search(remainder) and not same_day_resume:
            return {"code": code, "suspension_date": day.isoformat(), "scope": "FULL_SESSION",
                    "resume_date": None, "resume_time": None, "excerpt": match.group()}
    matches = list(_RESUME.finditer(compact))
    if len(matches) != 1:
        return None
    match = matches[0]
    start = date(*map(int, match.groups()[:3]))
    resume = date(*map(int, match.groups()[3:6]))
    if resume <= start:
        return None
    return {"code": code, "suspension_date": start.isoformat(), "scope": "FULL_SESSION",
            "resume_date": resume.isoformat(), "resume_time": match[7], "excerpt": match.group()}


def suspension_status(fact, positive_volume_dates):
    if fact is None:
        return "UNEXPLAINED_PROVIDER_GAP"
    if fact["suspension_date"] in positive_volume_dates:
        return "OFFICIAL_SUSPENSION_VOLUME_CONFLICT"
    return "OFFICIAL_FULL_DAY_SUSPENSION"
