"""Annual-report discovery, archival and disclosure verification."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import re

from ..io import compact, read_json, sha256, write_json
from ..sources.http import HEADERS, archive_request
from ..sources.pdf import extract_pdf_text_to_file

ANNUAL_TITLE = re.compile(r"(20\d{2})年年度报告")
ACTION_TERMS = re.compile(r"分红|收益分配|利润分配|份额.{0,4}(?:折算|拆分|分拆|合并)")
SHARE_FIELDS = (
    ("opening_shares", "本报告期期初基金份额总额", r"[0-9][0-9,]*\.\d{2}"),
    ("subscriptions", "本报告期基金总申购份额", r"[0-9][0-9,]*\.\d{2}"),
    ("redemptions", "本报告期基金总赎回份额", r"[0-9][0-9,]*\.\d{2}"),
    ("split_change_raw", "本报告期基金拆分变动份额", r"-|[0-9][0-9,]*\.\d{2}"),
    ("closing_shares", "本报告期期末基金份额总额", r"[0-9][0-9,]*\.\d{2}"),
)


def _day(value: str) -> date:
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError(f"invalid ISO date: {value!r}")
    return parsed


def index_coverage_listing_date(index: dict) -> str | None:
    return index.get("listing_date") or index.get("coverage_start")


def discover_annual_reports(index: dict, listing_date: str, target: str):
    """Pick the latest official annual report per required fiscal year."""
    listing = _day(listing_date)
    target_day = _day(target)
    by_year = {}
    for row in index.get("announcements", []):
        title = row.get("title") or ""
        if "年度报告" not in title or "摘要" in title or "提示性公告" in title:
            continue
        match = ANNUAL_TITLE.search(title)
        if not match:
            continue
        year = int(match.group(1))
        if not listing.year <= year <= target_day.year:
            continue
        current = by_year.get(year)
        if current is None or (row.get("date") or "") > (current.get("date") or ""):
            by_year[year] = {**row, "report_year": year}
    required_years = list(range(listing.year, target_day.year))
    return {
        "required_years": required_years,
        "discovered": [by_year[year] for year in sorted(by_year)],
        "missing_years": [year for year in required_years if year not in by_year],
        "by_year": by_year,
    }


def _after_last_compact(text: str, label: str, pattern: str):
    index = text.rfind(label)
    if index < 0:
        return None
    match = re.match(r"\s*(" + pattern + r")", text[index + len(label):])
    return match.group(1) if match else None


def parse_share_change_section(text: str):
    value = compact(text)
    number = r"[0-9][0-9,]*\.\d{2}"
    values = {}
    opening_contract = re.search(
        r"基金合同生效日(?:[（(][^()（）]{0,40}[)）])?基金份额总额(" + number + r")",
        value,
    )
    opening = _after_last_compact(value, "本报告期期初基金份额总额", number)
    if opening is None:
        opening = opening_contract.group(1) if opening_contract else None
    if opening is None:
        return None
    values["opening_shares"] = opening
    for key, labels, pattern in (
        ("subscriptions", (
            "本报告期基金总申购份额",
            "基金合同生效日起至报告期期末基金总申购份额",
        ), number),
        ("redemptions", (
            "本报告期基金总赎回份额",
            "基金合同生效日起至报告期期末基金总赎回份额",
        ), number),
        ("split_change_raw", (
            "本报告期基金拆分变动份额",
            "基金合同生效日起至报告期期末基金拆分变动份额",
        ), r"-|[0-9][0-9,]*\.\d{2}"),
        ("closing_shares", ("本报告期期末基金份额总额",), number),
    ):
        found = None
        for label in labels:
            found = _after_last_compact(value, label, pattern)
            if found is not None:
                break
        if found is None:
            return None
        values[key] = found
    opening = Decimal(values["opening_shares"].replace(",", ""))
    subscriptions = Decimal(values["subscriptions"].replace(",", ""))
    redemptions = abs(Decimal(values["redemptions"].replace(",", "")))
    split = Decimal(0) if values["split_change_raw"] == "-" else Decimal(
        values["split_change_raw"].replace(",", "")
    )
    closing = Decimal(values["closing_shares"].replace(",", ""))
    computed = opening + subscriptions - redemptions + split
    return {
        "opening_shares": str(opening),
        "subscriptions": str(subscriptions),
        "redemptions": str(-redemptions),
        "split_change_declared": values["split_change_raw"],
        "split_change": str(split),
        "closing_shares": str(closing),
        "computed_closing": str(computed),
        "difference": str(closing - computed),
    }


def _section_after_last(text: str, heading: str, end_prefix: str):
    index = text.rfind(heading)
    if index < 0:
        return None
    end = text.find(end_prefix, index + len(heading))
    if end < 0:
        end = len(text)
    return text[index + len(heading):end]


def parse_distribution_checks(text: str):
    result = {}
    for key, heading, end_prefix, section_name in (
        ("3.3", "3.3 过去三年基金的利润分配情况", "§4", "3.3 过去三年基金的利润分配情况"),
        ("7.4.11", "7.4.11 利润分配情况", "7.4.12", "7.4.11 利润分配情况"),
    ):
        body = _section_after_last(text, heading, end_prefix)
        if body is None:
            result[key] = {
                "section": section_name,
                "found": False,
                "no_distribution_confirmed": False,
                "excerpt": None,
            }
            continue
        value = compact(body)
        no_distribution = (
            "未进行利润分配" in value
            or "未向基金份额持有人分配利润" in value
            or "无利润分配" in value
        )
        result[key] = {
            "section": section_name,
            "found": True,
            "no_distribution_confirmed": no_distribution,
            "excerpt": value[:300],
        }
    return result


def parse_other_major_events(text: str):
    body = _section_after_last(text, "11.8 其他重大事件", "§12")
    if body is None:
        return {"section": "11.8 其他重大事件", "found": False, "action_keyword_hits": []}
    hits = ACTION_TERMS.findall(body)
    dates = re.findall(r"20\d{2}-\d{2}-\d{2}", body)
    return {
        "section": "11.8 其他重大事件",
        "found": True,
        "notice_entries_detected": len(dates),
        "action_keyword_hits": hits,
        "no_corporate_action_disclosed": not hits,
    }


def verify_annual_reports(
    symbol: str,
    index: dict,
    listing_date: str,
    target: str,
    archive_dir: Path,
    *,
    session,
    offline: bool = False,
    interval: float = 0.1,
    report_overrides: dict[str, str] | None = None,
):
    """Download, archive and parse annual reports discovered in disclosures."""
    code, market = symbol.split(".")
    archive_dir = Path(archive_dir).resolve()
    annual_dir = archive_dir / "annual_reports"
    annual_dir.mkdir(parents=True, exist_ok=True)
    ledger_path = annual_dir / "transport.json"
    ledger = json.loads(ledger_path.read_text(encoding="utf-8")) if ledger_path.is_file() else {}
    discovery = discover_annual_reports(index, listing_date, target)
    overrides = report_overrides or {}
    reports = {}
    checks = []
    for year, row in discovery["by_year"].items():
        url = overrides.get(str(year), row["url"])
        relative = f"{year}_annual_report.pdf"
        body, record = archive_request(
            session, annual_dir, ledger, f"annual.{year}", "GET", url,
            headers=HEADERS, relative=relative, offline=offline, interval=interval,
        )
        pdf_path = annual_dir / relative
        text_path = annual_dir / f"{year}_annual_report.txt"
        text_record = ledger.get(f"text.{year}")
        if (not text_path.is_file() or text_record is None
                or text_record.get("sha256") != sha256(text_path)):
            extract_pdf_text_to_file(pdf_path, text_path)
            ledger[f"text.{year}"] = {"sha256": sha256(text_path)}
        text = text_path.read_text(encoding="utf-8")
        distribution_checks = parse_distribution_checks(text)
        share_changes = parse_share_change_section(text)
        other_events = parse_other_major_events(text)
        value = compact(text)
        identity_ok = code in value and "年度报告" in value
        no_distribution = all(
            item.get("no_distribution_confirmed")
            for item in distribution_checks.values()
        )
        distribution_disclosed = any(
            item.get("found") and not item.get("no_distribution_confirmed")
            for item in distribution_checks.values()
        )
        share_balanced = (
            share_changes is not None
            and Decimal(share_changes["difference"]) == 0
        )
        if not identity_ok:
            status = "UNVERIFIED_IDENTITY"
        elif not share_balanced:
            status = "SHARE_CHANGE_UNVERIFIED"
        elif distribution_checks["3.3"]["found"] and distribution_checks["7.4.11"]["found"]:
            status = "PASS" if no_distribution else (
                "EVENTS_DISCLOSED" if distribution_disclosed else "UNVERIFIED_DISTRIBUTION"
            )
        else:
            status = "UNVERIFIED_DISTRIBUTION"
        reports[str(year)] = {
            "report_year": year,
            "announcement": row,
            "source_url": url,
            "document": str(relative),
            "document_sha256": record["sha256"],
            "text_file": text_path.name,
            "text_sha256": sha256(text_path),
            "retrieved_at": record.get("started_at"),
            "identity_check": identity_ok,
            "distribution_checks": distribution_checks,
            "no_distribution_confirmed": no_distribution,
            "distribution_disclosed": distribution_disclosed,
            "share_changes": share_changes,
            "share_change_balanced": share_balanced,
            "other_major_events": other_events,
            "status": status,
        }
        checks.append({"report_year": year, "status": status})
    write_json(ledger_path, ledger)
    missing_years = discovery["missing_years"]
    if missing_years:
        status = "MISSING_ANNUAL_REPORTS"
    elif any(row["status"] == "UNVERIFIED_IDENTITY" for row in reports.values()):
        status = "UNVERIFIED_IDENTITY"
    elif any(row["status"] == "SHARE_CHANGE_UNVERIFIED" for row in reports.values()):
        status = "SHARE_CHANGE_UNVERIFIED"
    elif any(row["status"] in {"UNVERIFIED_DISTRIBUTION"} for row in reports.values()):
        status = "UNVERIFIED_DISTRIBUTION"
    elif any(row["status"] == "EVENTS_DISCLOSED" for row in reports.values()):
        status = "EVENTS_DISCLOSED"
    elif not reports:
        status = "NO_ANNUAL_REPORT_REQUIRED"
    else:
        status = "PASS"
    result = {
        "symbol": symbol,
        "status": status,
        "coverage_start": listing_date,
        "coverage_end": target,
        "required_report_years": discovery["required_years"],
        "missing_report_years": missing_years,
        "reports": reports,
        "checks": checks,
        "unexplained_share_change": sum(
            1 for row in reports.values()
            if row.get("share_changes") is None
            or Decimal(row["share_changes"]["difference"]) != 0
        ),
        "no_cash_distributions_confirmed": all(
            row.get("no_distribution_confirmed") for row in reports.values()
        ) if reports else True,
    }
    write_json(annual_dir / "verification.json", result)
    return result


__all__ = [
    "ANNUAL_TITLE",
    "ACTION_TERMS",
    "SHARE_FIELDS",
    "discover_annual_reports",
    "index_coverage_listing_date",
    "parse_distribution_checks",
    "parse_other_major_events",
    "parse_share_change_section",
    "verify_annual_reports",
]
