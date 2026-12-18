from datetime import date, timedelta
import json
from pathlib import Path
import shutil
import sys

import pytest

from scripts.maintenance import calendars as gov
from src.market_facts.calendar import SessionCalendar
from src.common.trading_calendar import default_calendar

ROOT = Path(__file__).resolve().parents[2]
HK = Path("config/market_calendars/XHKG.json")
REVIEW = Path("config/calendar_reviews/XHKG-2027.json")


@pytest.fixture
def copy_root(tmp_path):
    tmp_path = tmp_path / "repo"
    for path in (HK, REVIEW, Path("config/a_share_calendar.json"), HK.with_name("XSHG.json")):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / path, tmp_path / path)
    return tmp_path


def write_calendar(path, raw):
    raw.pop("sha256", None)
    raw["sha256"] = gov.digest(raw)
    path.write_text(json.dumps(raw))


def test_hk_review_and_holiday_boundaries():
    c = SessionCalendar.load(ROOT / HK)
    gov.check_hk(ROOT, ROOT / HK, c)
    closes = {k: v for k, v in c.closes.items() if k.startswith("2027-")}
    assert len(closes) == 248
    assert {k for k, v in closes.items() if "T04:" in v} == {
        "2027-02-05",
        "2027-12-24",
        "2027-12-31",
    }
    assert closes["2027-01-04"] == "2027-01-04T08:00:00+00:00"
    assert c.expected_session(date(2027, 1, 3)) == date(2026, 12, 31)
    assert c.expected_session(date(2027, 2, 9)) == date(2027, 2, 5)
    assert c.expected_session(date(2027, 12, 27)) == date(2027, 12, 24)
    with pytest.raises(ValueError, match="outside coverage"):
        c.expected_session(c.end + timedelta(days=1))


def test_expiry_is_per_market_and_fail_closed(monkeypatch, capsys):
    for name, c in (
        ("SSE_A", default_calendar(ROOT)),
        ("XSHG", SessionCalendar.load(ROOT / HK.with_name("XSHG.json"))),
        ("XHKG", SessionCalendar.load(ROOT / HK)),
    ):
        for days, expected in [(31, "OK"), (30, "EXPIRING"), (0, "EXPIRING"), (-1, "EXPIRED")]:
            rows = gov.audit(ROOT, c.end - timedelta(days=days))
            assert rows[name]["status"] == expected
            assert "CN_consistency" not in rows
    after = default_calendar(ROOT).end + timedelta(days=1)
    monkeypatch.setattr(sys, "argv", ["calendars", "--as-of", str(after)])
    with pytest.raises(SystemExit) as error:
        gov.main()
    assert error.value.code == 1
    assert json.loads(capsys.readouterr().out)["calendars"]["SSE_A"]["status"] == "EXPIRED"


@pytest.mark.parametrize("day", ["2027-02-05", "2026-12-31"])
def test_rehashed_edits_are_detected(copy_root, day):
    path = copy_root / HK
    raw = json.loads(path.read_text())
    raw["closes"][day] = day + "T08:00:00+00:00"
    write_calendar(path, raw)
    assert gov.audit(copy_root, date(2026, 12, 1))["XHKG"]["status"] == "INVALID"


def test_missing_review_and_cn_drift(copy_root):
    (copy_root / REVIEW).unlink()
    path = copy_root / HK.with_name("XSHG.json")
    raw = json.loads(path.read_text())
    day = raw["sessions"].pop()
    del raw["closes"][day]
    write_calendar(path, raw)
    rows = gov.audit(copy_root, date(2026, 12, 1))
    assert rows["XHKG"]["status"] == rows["CN_consistency"]["status"] == "INVALID"


def test_stage_only_reproduces_hk_and_rejects_overwrite(copy_root):
    path = copy_root / HK
    original = json.loads(path.read_text())
    raw = json.loads(path.read_text())
    raw["end"] = "2026-12-31"
    raw["version"] = raw.pop("annual_reviews")["2027"]["prior_version"]
    raw["sessions"] = [k for k in raw["sessions"] if k <= raw["end"]]
    raw["closes"] = {k: raw["closes"][k] for k in raw["sessions"]}
    write_calendar(path, raw)
    output = copy_root.parent / "stage"
    with pytest.raises(ValueError, match="isolated"):
        gov.stage_hk(copy_root, 2027, path.parent)
    assert gov.stage_hk(copy_root, 2027, output) == original["sha256"]
    assert list(output.iterdir()) == [output / "XHKG.json"]
    with pytest.raises(FileExistsError):
        gov.stage_hk(copy_root, 2027, output)
    assert json.loads(path.read_text()) == raw
    review = json.loads((copy_root / REVIEW).read_text())
    review["holidays"].pop()
    (copy_root / REVIEW).write_text(json.dumps(review))
    with pytest.raises(ValueError, match="disagree"):
        gov.stage_hk(copy_root, 2027, copy_root.parent / "bad")


@pytest.mark.parametrize(
    "field,value",
    [
        ("reference", None),
        ("reference", "CT/999/26"),
        ("published", "2026-02-30"),
        ("published", "2025-06-01"),
        ("pdf_sha256", "x" * 64),
        ("pdf_sha256", None),
        ("previous_sha256", "abc"),
        ("url", "https://www.hkex.com.hk/unrelated.pdf"),
    ],
)
def test_bad_review_even_after_rehash(copy_root, field, value):
    review = json.loads((copy_root / REVIEW).read_text())
    if value is None:
        del review[field]
    else:
        review[field] = value
    (copy_root / REVIEW).write_text(json.dumps(review))
    raw = json.loads((copy_root / HK).read_text())
    raw["annual_reviews"]["2027"]["review_sha256"] = gov.digest(review)
    write_calendar(copy_root / HK, raw)
    with pytest.raises(ValueError):
        gov.review_for(copy_root, 2027)
    assert gov.audit(copy_root, date(2026, 12, 18))["XHKG"]["status"] == "INVALID"


@pytest.mark.parametrize("output", ["", "  "])
def test_cli_rejects_empty_output(monkeypatch, output):
    monkeypatch.setattr(sys, "argv", ["calendars", "--stage-hk", "2028", "--output", output])
    with pytest.raises(SystemExit) as error:
        gov.main()
    assert error.value.code == 2


def test_staging_rejects_workspace_and_aliases(copy_root, monkeypatch):
    alias = copy_root.parent / "alias"
    alias.symlink_to(copy_root, target_is_directory=True)
    monkeypatch.chdir(copy_root.parent)
    for output in (
        Path("."),
        copy_root,
        copy_root / "data",
        copy_root / "outputs",
        alias / "data",
        copy_root / "../repo/config",
        copy_root.parent,
    ):
        with pytest.raises(ValueError, match="isolated"):
            gov.stage_hk(copy_root, 2028, output)
    assert not (copy_root / "data").exists()
    assert not (copy_root / "outputs").exists()
    assert not (copy_root / "XHKG.json").exists()
