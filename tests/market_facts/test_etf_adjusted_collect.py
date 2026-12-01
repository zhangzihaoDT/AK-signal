from datetime import date, datetime, timezone
import csv
import hashlib
import json

import pytest

from src.market_facts.etf_adjusted import read_adjusted_closes, read_adjusted_manifest
from src.market_facts.etf_adjusted_collect import collect
from src.market_facts.etf_adjusted_plan import FIELDS, freeze_plan

TARGET = date(2026, 11, 30)
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
DAYS = ["2024-12-02", "2025-06-02", "2026-11-30"]


def fixture(tmp_path, codes=("159001.SZ", "159002.SZ")):
    calendar = tmp_path / "calendar.json"
    payload = dict(exchange="XSHG", start="2024-11-30", end=str(TARGET),
                   version="fixture", authority="synthetic", sessions=DAYS,
                   closes={d: d + "T15:00:00+08:00" for d in DAYS})
    payload["sha256"] = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    calendar.write_text(json.dumps(payload))
    evidence = tmp_path / "evidence.csv"
    with evidence.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        for symbol in codes:
            writer.writerow(dict(provider_symbol=symbol, primary_stratum="domestic_equity",
                                 listing_date="2020-01-02", listing_evidence="https://example.org/listing",
                                 identity_verified="true", stratum_evidence="https://example.org/product"))
    return tmp_path / "pilot", freeze_plan(TARGET, evidence), calendar


class Source:
    def __init__(self, fail=0, missing=None, bad_identity=False):
        self.calls = []
        self.fail = fail
        self.missing = missing
        self.bad_identity = bad_identity

    def identity(self, symbol):
        self.calls.append(("identity", symbol))
        if self.fail:
            self.fail -= 1
            raise ConnectionError("fake secret must not appear in receipt")
        return [dict(symbol=symbol, exchange="SSE" if self.bad_identity else "SZSE",
                     currency="CNY", name_cn="fixture")]

    def bars(self, symbol, start, target):
        self.calls.append(("history", symbol))
        return [dict(timestamp=d + "T00:00:00+08:00", trade_session="Intraday", close=str(i + 1))
                for i, d in enumerate(DAYS) if d != self.missing and start <= date.fromisoformat(d) <= target]


def run(batch, plan, calendar, source, **kwargs):
    settings = dict(allow_incomplete=True, interval=0, backoff=0, sleep=lambda _: None,
                    clock_now=lambda: NOW)
    return collect(batch, plan, calendar, source, **(settings | kwargs))


def test_partial_plan_requires_explicit_opt_in(tmp_path):
    batch, plan, calendar = fixture(tmp_path)
    source = Source()
    with pytest.raises(ValueError, match="incomplete"):
        run(batch, plan, calendar, source, allow_incomplete=False)
    assert source.calls == []


def test_budget_resume_and_idempotent_cached_requests(tmp_path):
    batch, plan, calendar = fixture(tmp_path)
    first = Source()
    result = run(batch, plan, calendar, first, max_requests=3)
    assert result["status"] == "PARTIAL"
    assert result["available_symbols"] == 1
    assert result["run"]["sdk_operation_attempts"] == 3
    assert first.calls == [("identity", "159001.SZ"), ("history", "159001.SZ"),
                           ("identity", "159002.SZ")]
    second = Source()
    result = run(batch, plan, calendar, second)
    assert second.calls == [("history", "159002.SZ")]
    assert result["available_symbols"] == 2
    assert result["status"] == "PARTIAL"  # Only two of the 30 evidenced slots.
    assert result["complete_session_symbols"] == 2
    manifest = read_adjusted_manifest(batch / "manifest.json", TARGET)
    assert manifest["collection_version"] == "1.1"
    assert manifest["pipeline_version"] == "1.0"
    assert all(x["source_adapter"] == "longbridge_sdk" for x in manifest["instruments"])
    assert all(not x["point_in_time_verified"] for x in manifest["instruments"])
    assert len(read_adjusted_closes(batch / "manifest.json", TARGET, "159001")) == 3
    third = Source()
    result = run(batch, plan, calendar, third)
    assert third.calls == []
    assert result["run"]["sdk_operation_attempts"] == 0


def test_retry_and_secret_safe_receipt(tmp_path):
    batch, plan, calendar = fixture(tmp_path, ("159001.SZ",))
    source = Source(fail=1)
    delays = []
    report = run(batch, plan, calendar, source, backoff=2, sleep=delays.append)
    assert source.calls.count(("identity", "159001.SZ")) == 2
    assert 2 in delays
    assert report["available_symbols"] == 1
    checkpoint = (batch / "checkpoint.json").read_text()
    assert "ConnectionError" in checkpoint
    assert "fake secret" not in checkpoint


def test_circuit_breaker_keeps_every_planned_row(tmp_path):
    batch, plan, calendar = fixture(tmp_path)
    source = Source(fail=99)
    report = run(batch, plan, calendar, source, failure_limit=2)
    assert len(source.calls) == 2
    assert report["status"] == "UNAVAILABLE"
    assert len(report["coverage"]) == 2
    assert all(row["status"] == "CIRCUIT_OPEN" for row in report["coverage"])
    assert report["candidate_manifest"] is None
    assert not (batch / "manifest.json").exists()


@pytest.mark.parametrize("missing, expected, available", [
    ("2025-06-02", "GAPPED", 1),
    ("2026-11-30", "TARGET_CLOSE_MISSING", 0),
])
def test_gaps_are_not_filled(tmp_path, missing, expected, available):
    batch, plan, calendar = fixture(tmp_path, ("159001.SZ",))
    report = run(batch, plan, calendar, Source(missing=missing))
    assert report["coverage"][0]["status"] == expected
    assert report["coverage"][0]["missing_dates"] == [missing]
    assert report["available_symbols"] == available
    assert report["complete_session_symbols"] == 0
    assert len(list((batch / "raw").glob("*.history.*.json"))) == 1


def test_invalid_identity_archived_not_used(tmp_path):
    batch, plan, calendar = fixture(tmp_path, ("159001.SZ",))
    source = Source(bad_identity=True)
    report = run(batch, plan, calendar, source)
    assert source.calls == [("identity", "159001.SZ")]
    assert report["coverage"][0]["status"] == "INVALID_RESPONSE"
    assert len(list((batch / "raw").glob("*.identity.*.json"))) == 1


def test_cached_tampering_and_changed_plan_are_rejected(tmp_path):
    batch, plan, calendar = fixture(tmp_path, ("159001.SZ",))
    run(batch, plan, calendar, Source())
    state = json.loads((batch / "checkpoint.json").read_text())
    path = batch / state["records"]["159001.SZ"]["bars"]["response"]
    path.write_text("corrupt")
    with pytest.raises(ValueError, match="SHA-256"):
        run(batch, plan, calendar, Source())
    plan["sources"]["other"] = "different"
    with pytest.raises(ValueError, match="resume plan/calendar changed"):
        run(batch, plan, calendar, Source())


def test_recover_archived_checkpoint_without_new_request(tmp_path):
    batch, plan, calendar = fixture(tmp_path, ("159001.SZ",))
    run(batch, plan, calendar, Source())
    path = batch / "checkpoint.json"
    state = json.loads(path.read_text())
    entry = state["records"]["159001.SZ"]
    # Simulate an interruption after history SHA-256 was saved but before promotion.
    entry["attempts"][-1]["status"] = "ARCHIVED"
    entry.pop("bars")
    entry["status"] = "INTERRUPTED"
    path.write_text(json.dumps(state))
    source = Source()
    report = run(batch, plan, calendar, source)
    assert report["available_symbols"] == 1
    assert source.calls == []


def test_target_close_guard_before_network(tmp_path):
    batch, plan, calendar = fixture(tmp_path)
    source = Source()
    with pytest.raises(ValueError, match="not complete"):
        run(batch, plan, calendar, source,
            clock_now=lambda: datetime(2026, 11, 30, 6, tzinfo=timezone.utc))
    assert source.calls == []


def test_backfill_keeps_missing_listing_in_denominator(tmp_path):
    from src.market_facts.etf_adjusted_backfill import freeze_backfill

    batch, _, calendar = fixture(tmp_path)
    roster = tmp_path / "roster.csv"
    roster.write_text("exchange,fund_code,listing_date\nSZSE,159001,2020-01-02\nSSE,510050,\n")
    roster_manifest = tmp_path / "roster.json"
    roster_manifest.write_text(json.dumps({
        "snapshot_date": TARGET.isoformat(), "total": 2,
        "sha256": {"roster.csv": hashlib.sha256(roster.read_bytes()).hexdigest()},
        "sources": {"SZSE": "https://example.org/roster"},
    }))
    plan = freeze_backfill(TARGET, roster_manifest)
    source = Source()
    report = run(batch, plan, calendar, source)
    assert report["planned_slots"] == 2
    assert report["available_symbols"] == 1
    assert report["status"] == "PARTIAL"
    assert report["coverage"][-1] == {
        "provider_symbol": "510050.SH", "status": "LISTING_DATE_UNVERIFIED",
    }
    assert source.calls == [("identity", "159001.SZ"), ("history", "159001.SZ")]

    roster.write_text(roster.read_text() + "SSE,510300,\n")
    with pytest.raises(ValueError, match="SHA-256"):
        freeze_backfill(TARGET, roster_manifest)


def test_reuse_same_target_without_sdk_operations(tmp_path):
    from src.market_facts.etf_adjusted_backfill import SCOPE
    from src.market_facts.etf_adjusted_plan import window_start

    batch, plan, calendar = fixture(tmp_path, ("159001.SZ",))
    first = run(batch, plan, calendar, Source())
    assert first["available_symbols"] == 1
    roster_plan = {
        "scope": SCOPE, "target": str(TARGET), "roster_date": str(TARGET),
        "window_start": str(window_start(TARGET)),
        "records": [{"provider_symbol": "159001.SZ", "listing_date": "2020-01-02",
                     "listing_evidence": "https://example.org/listing"}],
    }
    source = Source()
    result = run(tmp_path / "backfill", roster_plan, calendar, source, reuse_batches=[batch])
    assert result["status"] == "COMPLETE"
    assert result["coverage"][0]["attempt_count"] == 0
    assert result["coverage"][0]["reused_from"]["batch"] == str(batch)
    assert result["reuse_candidates"][0]["status"] == "VERIFIED"
    assert source.calls == []


def test_provider_monthly_quota_stops_without_retry(tmp_path):
    from longbridge.openapi import ErrorKind, OpenApiException

    class QuotaSource(Source):
        def bars(self, symbol, start, target):
            self.calls.append(("history", symbol))
            raise OpenApiException(ErrorKind.OpenApi, 301607, "fixture-trace", "sensitive message")

    batch, plan, calendar = fixture(tmp_path)
    source = QuotaSource()
    result = run(batch, plan, calendar, source)
    assert source.calls == [("identity", "159001.SZ"), ("history", "159001.SZ")]
    assert result["run"]["stop_reason"] == "MONTHLY_HISTORY_QUOTA_EXHAUSTED"
    assert all(row["status"] == result["run"]["stop_reason"] for row in result["coverage"])
    assert result["coverage"][0]["attempts"][-1]["provider_code"] == 301607
    assert "sensitive message" not in (batch / "collection_report.json").read_text()
