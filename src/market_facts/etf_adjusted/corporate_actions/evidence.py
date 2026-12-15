"""Replayable official disclosure archives and suspension evidence primitives."""
from __future__ import annotations

from datetime import date
from pathlib import Path
import re

from ..io import checked_archive, sha256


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


def suspension_fact(text, code, *, corroborating_text=None, corroborating_date=None,
                    announcement_date=None):
    """Recognize a full-session halt, including a result-day resumption."""
    compact = re.sub(r"\s+", "", text)
    corroborating = re.sub(r"\s+", "", corroborating_text or "")

    def identities(value):
        return set(re.findall(
            r"(?:基金代码|产品代码|证券代码|交易代码|基金主代码|代码)[:：]?(\d{6})(?!\d)",
            value,
        ))

    primary_ids = identities(compact)
    supporting_ids = identities(corroborating)
    if primary_ids and primary_ids != {code}:
        return None
    if supporting_ids and supporting_ids != {code}:
        return None
    if not primary_ids and not (corroborating and supporting_ids == {code}):
        return None

    full_day_matches = list(_FULL_DAY.finditer(compact))
    if len(full_day_matches) == 1:
        match = full_day_matches[0]
        remainder = re.split(r"[。；]", compact[match.end():], maxsplit=1)[0]
        day = date(*map(int, match.groups()))
        same_day_resume = any(date(*map(int, item.groups())) == day
                              for item in _RESUME_AT.finditer(compact))
        if not _PARTIAL.search(remainder) and not same_day_resume:
            return {"code": code, "suspension_date": day.isoformat(), "scope": "FULL_SESSION",
                    "resume_date": None, "resume_time": None, "excerpt": match.group()}

    resume_matches = list(_RESUME.finditer(compact))
    if len(resume_matches) == 1:
        match = resume_matches[0]
        start = date(*map(int, match.groups()[:3]))
        resume = date(*map(int, match.groups()[3:6]))
        if resume > start:
            return {"code": code, "suspension_date": start.isoformat(), "scope": "FULL_SESSION",
                    "resume_date": resume.isoformat(), "resume_time": match[7],
                    "resume_date_source": "issuer_document_text",
                    "excerpt": match.group()}

    start_candidates = []
    for source in (compact, corroborating):
        for start_match in re.finditer(
            r"计票(?:之)?日[^0-9]{0,30}" + _DATE, source
        ):
            context = source[max(0, start_match.start() - 24):start_match.end() + 120]
            if re.search(r"(?:上午)?开市起.{0,80}停牌", context):
                start_candidates.append((
                    date(*map(int, start_match.groups())), context
                ))
    if len({day for day, _ in start_candidates}) != 1:
        return None
    start, start_context = start_candidates[0]

    combined = compact + corroborating
    resume_patterns = (
        r"(?:表决结果公告日|本公告发布日|公告发布日)[^0-9]{0,30}"
        + _DATE + r"[^。；]{0,40}?(10[:：]30)[^。；]{0,20}(?:起)?复牌",
        r"(?:表决结果公告日|本公告发布日|公告发布日)[^0-9]{0,30}"
        + _DATE + r"[^。；]{0,40}?(10[:：]30)停牌[^。；]{0,20}(?:10[:：]30后)?复牌",
    )
    resumes = []
    for pattern in resume_patterns:
        resumes.extend(re.finditer(pattern, combined))
    if resumes:
        parsed = {
            (date(*map(int, match.groups()[:3])), match.groups()[3].replace("：", ":"))
            for match in resumes
        }
        if len(parsed) != 1:
            return None
        resume, resume_time = next(iter(parsed))
        resume_date_source = "issuer_document_text"
    else:
        has_result_day_clause = bool(re.search(
            r"表决结果公告日[^。；]{0,50}(?:上午)?10[:：]30", combined
        ))
        primary_is_result = bool(re.search(r"表决结果|会议情况", compact))
        support_is_result = bool(re.search(r"表决结果|会议情况", corroborating))
        result_date_text = (
            announcement_date if primary_is_result
            else corroborating_date if support_is_result else None
        )
        try:
            resume = date.fromisoformat(result_date_text or "")
        except (ValueError, TypeError):
            return None
        if not (corroborating and has_result_day_clause
                and (primary_is_result or support_is_result)):
            return None
        resume_time = "10:30"
        resume_date_source = (
            "issuer_announcement_index_date"
            if primary_is_result else "corroborating_issuer_index_date"
        )

    if resume <= start:
        return None
    return {
        "code": code, "suspension_date": start.isoformat(), "scope": "FULL_SESSION",
        "resume_date": resume.isoformat(), "resume_time": resume_time,
        "resume_date_source": resume_date_source,
        "excerpt": start_context, "resume_excerpt": (
            resumes[0].group() if resumes else "表决结果公告日上午10:30复牌"
        ),
    }


def suspension_status(fact, positive_volume_dates):
    if fact is None:
        return "UNEXPLAINED_PROVIDER_GAP"
    if fact["suspension_date"] in positive_volume_dates:
        return "OFFICIAL_SUSPENSION_VOLUME_CONFLICT"
    return "OFFICIAL_FULL_DAY_SUSPENSION"


__all__ = ["DisclosureArchive", "suspension_fact", "suspension_status"]
