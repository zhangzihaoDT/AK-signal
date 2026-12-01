from datetime import date
import csv

import pytest

from src.market_facts.etf_adjusted_plan import FIELDS, QUOTAS, freeze_plan, validate_plan

TARGET = date(2026, 11, 30)


def evidence(tmp_path, rows):
    path = tmp_path / "evidence.csv"
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def row(symbol, stratum="recent_listing", listing="2025-01-02", **extra):
    return dict(provider_symbol=symbol, primary_stratum=stratum, listing_date=listing,
                listing_evidence="https://example.org/listing", identity_verified="true",
                **extra)


def test_plan_records_real_shortfall_and_stable_selection(tmp_path):
    rows = [row(f"15900{i}.SZ") for i in range(6)]
    path = evidence(tmp_path, rows[::-1])
    result = freeze_plan(TARGET, path)
    assert sum(QUOTAS.values()) == 30
    assert result["complete"] is False
    assert result["missing_slots"]["recent_listing"] == 0
    assert sum(result["missing_slots"].values()) == 25
    assert [r["provider_symbol"] for r in result["instruments"]] == [r["provider_symbol"] for r in rows[:5]]
    assert validate_plan(result)[0] == TARGET


def test_event_without_evidence_rejected(tmp_path):
    path = evidence(tmp_path, [row("159001.SZ", "dividend", event_date="2026-01-05")])
    with pytest.raises(ValueError, match="stratum evidence"):
        freeze_plan(TARGET, path)


def test_unverified_and_future_listing_rejected(tmp_path):
    item = row("159001.SZ", listing="2027-01-01")
    with pytest.raises(ValueError, match="listing after target"):
        freeze_plan(TARGET, evidence(tmp_path, [item]))
    item.update(listing_date="2025-01-02", identity_verified="false")
    with pytest.raises(ValueError, match="unverified"):
        freeze_plan(TARGET, evidence(tmp_path, [item]))


def test_duplicate_symbol_and_invalid_event_window(tmp_path):
    item = row("159001.SZ")
    with pytest.raises(ValueError, match="duplicate"):
        freeze_plan(TARGET, evidence(tmp_path, [item, item]))
    item = row("159002.SZ", "split", event_date="2024-12-02",
               stratum_evidence="https://example.org/event")
    with pytest.raises(ValueError, match="outside effective window"):
        freeze_plan(TARGET, evidence(tmp_path, [item]))


def test_tampered_quota_is_rejected(tmp_path):
    plan = freeze_plan(TARGET, evidence(tmp_path, [row("159001.SZ")]))
    plan["complete"] = True
    with pytest.raises(ValueError, match="quota accounting"):
        validate_plan(plan)
