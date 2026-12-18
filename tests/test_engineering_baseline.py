"""Offline regression coverage for the four 2350767 Ruff findings."""

import hashlib
import json
import logging
from pathlib import Path
import sys

import pandas as pd
import pytest

from scripts.validation import etf_adjustment_engine as engine
from scripts.validation import etf_corporate_action_store as actions
from src.common.indicators import hpr
from src.etf_signal import cli
from src.research import cli as research


def test_basket_without_command_shows_help(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["research", "basket"])
    with pytest.raises(SystemExit) as error:
        research.main()
    assert error.value.code == 2
    assert "compare" in capsys.readouterr().out


def test_indexed_capture_reuses_approved_ledger(tmp_path, monkeypatch):
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    (evidence / "approved_ledger.json").write_text('{"159221.SZ": {}}')
    monkeypatch.setattr(engine, "OUT", tmp_path)
    monkeypatch.setattr(actions, "frozen_inputs", lambda: ({}, {"159221.SZ": {}}, {}))
    monkeypatch.setattr(actions, "get_response", lambda *a, **k: pytest.fail("unexpected fetch"))
    actions.collect(tmp_path / "indexed", "indexed")
    assert not (tmp_path / "indexed/transport.json").exists()


def test_replay_receipt_identifies_imported_hpr(tmp_path, monkeypatch):
    for name in ("PILOT", "V1", "SEMANTICS"):
        monkeypatch.setattr(engine, name, tmp_path)
    monkeypatch.setattr(engine, "EVENT_AUDIT", tmp_path / "event.json")
    monkeypatch.setattr(engine, "OFFICIAL", {})
    monkeypatch.setattr(engine, "CONTROLS", ())
    monkeypatch.setattr(engine, "audit_suspensions", lambda *args: [])

    def save(name, value):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(value))
        return engine.digest(path)

    (tmp_path / "sessions.csv").write_text("trade_date\n")
    manifest = save(
        "manifest.json",
        {
            "calendar": {"csv_sha256": engine.digest(tmp_path / "sessions.csv")},
            "as_of": engine.ANCHOR,
            "completed_through": engine.ANCHOR,
            "instruments": [],
        },
    )
    save("event.json", {"candidate_manifest_sha256": manifest})
    save("receipt.json", {"transport_sha256": save("transport.json", {})})
    save("raw_tencent/transport.json", {})
    save("evidence/approved_ledger.json", {})
    engine.run(tmp_path)
    receipt = json.loads((tmp_path / "receipt.json").read_text())
    assert engine.load_hpr() is hpr.calculate
    assert (
        receipt["hpr_engine_sha256"] == hashlib.sha256(Path(hpr.__file__).read_bytes()).hexdigest()
    )


def test_em_probe_preserves_failure_and_empty_results(monkeypatch):
    calls = []

    def fetch(code, **kwargs):
        calls.append(kwargs)
        if code == "520690":
            raise TimeoutError
        return pd.DataFrame({"close": [1] if code == "510050" else []})

    monkeypatch.setattr(cli.data_source, "fetch_etf_hist", fetch)
    monkeypatch.setattr(cli.data_source, "clear_fetch_stats", lambda: None)
    monkeypatch.setattr(cli.data_source, "reset_em_circuit_breakers", lambda: None)
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: None)
    assert cli._run_em_probe(logging.getLogger(), "20261217") == {
        "510050": "ok",
        "588000": "empty_response",
        "520690": "TimeoutError",
    }
    assert calls == [dict(start_date="20261207", end_date="20261217", sources=("em",))] * 3
