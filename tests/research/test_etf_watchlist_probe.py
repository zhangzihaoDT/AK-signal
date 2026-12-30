from datetime import datetime
import json
from types import SimpleNamespace

import pandas as pd
import pytest
import requests

from src.research import etf_watchlist_daily as daily


TARGET = "2026-12-01"
REFERENCE_PANEL = {"510300", "588000", "513330", "159915", "159530", "159941"}


class Response:
    def __init__(self, status=200, rows=None, headers=None, body=None, symbol="sh510300"):
        self.status_code = status
        self.headers = headers or {}
        self._rows = rows
        self._body = body
        self._symbol = symbol

    @property
    def content(self):
        if self._body is not None:
            return self._body
        return f'var KLC_KL_{self._symbol} = "payload";'.encode()

    @property
    def text(self):
        return self.content.decode()


class Transport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def get(self, *args, **kwargs):
        self.calls += 1
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def frame(rows):
    return pd.DataFrame(rows, columns=["date", "close"])


def test_sina_probe_panel_starts_with_reference_six_and_rotates():
    codes = daily.cohort_codes()
    first = daily.sina_probe_panel(codes)
    assert set(first) == REFERENCE_PANEL
    assert len(first) == len(set(first)) == 6
    second = daily.sina_probe_panel(codes, 1)
    assert len(second) == len(set(second)) == 6
    assert set(daily.SINA_PROBE_FIXED) <= set(second)
    assert set(second) != set(first)
    assert any(code.startswith(("5", "6")) for code in second)
    assert any(not code.startswith(("5", "6")) for code in second)


@pytest.mark.parametrize(
    ("rows", "reason"),
    [
        (None, "ENVELOPE_MISMATCH"),
        ([], "EMPTY_ROWS"),
        ([{"date": "2026-11-28", "close": 1.0}], "OLDER_THAN_TARGET"),
        ([{"date": "2026-12-02", "close": 1.0}], "TARGET_GAP"),
        (None, "DECODE_OR_SCHEMA_ValueError"),
        ([{"date": TARGET, "close": 1.0}, {"date": TARGET, "close": 1.1}], "DUPLICATE_TARGET"),
        ([{"date": TARGET, "close": -1}], "INVALID_CLOSE"),
        ([{"date": TARGET, "close": "1.234"}], "TARGET_PRESENT"),
    ],
)
def test_sina_response_classification(rows, reason):
    symbol = "sh510300"

    def decode(code, got_symbol, payload):
        if reason == "DECODE_OR_SCHEMA_ValueError":
            raise ValueError("bad rows")
        return frame(rows)

    text = 'var KLC_KL_sh999999 = "payload";' if reason == "ENVELOPE_MISMATCH" else (
        f'var KLC_KL_{symbol} = "payload";'
    )
    got, result, last, message = daily.classify_sina_response(
        text, "510300", symbol, TARGET, decode_rows=decode,
    )
    assert got == reason
    assert (result is not None) == (reason == "TARGET_PRESENT")
    if reason != "ENVELOPE_MISMATCH" and rows:
        assert last == max(item["date"] for item in rows)


def test_request_sina_once_archives_http_429_headers_without_raising(tmp_path):
    response = Response(429, headers={"Retry-After": "7", "ETag": '"v1"'})
    outcome = daily.request_sina_once(tmp_path, "510300", TARGET, Transport([response]))
    assert outcome.reason == "HTTP_429"
    assert outcome.temporary and outcome.http_status == 429
    assert outcome.retry_after == 7
    capture = json.loads(next((tmp_path / "raw").glob("*.json")).read_text())
    capture = next(item for item in (json.loads(p.read_text()) for p in (tmp_path / "raw").glob("*.json"))
                   if item.get("http_status") == 429)
    assert capture["outcome"] == "HTTP_429"
    assert capture["http_headers"] == {"retry-after": "7", "etag": '"v1"'}
    assert capture["provider_symbol"] == "sh510300"
    assert len(capture["sha256"]) == 64


def test_request_sina_once_decodes_and_records_target_rows(tmp_path, monkeypatch):
    rows = frame([{"date": TARGET, "close": "1.234"}])
    monkeypatch.setattr(daily, "decode_sina_rows", lambda *args: rows)
    outcome = daily.request_sina_once(
        tmp_path, "510300", TARGET, Transport([Response(200)]),
    )
    assert outcome.reason == "TARGET_PRESENT"
    assert outcome.frame["close"].tolist() == ["1.234"]
    capture = json.loads(next((tmp_path / "raw").glob("*.json")).read_text())
    assert capture["target_rows"] == 1
    assert capture["last_decoded_date"] == TARGET
    assert capture["outcome"] == "TARGET_PRESENT"


def test_fetch_sina_retries_transient_http_then_succeeds(tmp_path, monkeypatch):
    rows = frame([{"date": TARGET, "close": "1.234"}])
    monkeypatch.setattr(daily, "decode_sina_rows", lambda *args: rows)
    sleeps = []
    monkeypatch.setattr(daily.time, "sleep", sleeps.append)
    transport = Transport([Response(503, headers={"Retry-After": "4"}), Response(200)])
    got, capture = daily.fetch_sina(tmp_path, "510300", TARGET, transport, 0.1)
    assert len(got) == 1 and capture["http_status"] == 200
    assert transport.calls == 2
    assert sleeps == [4]


def test_fetch_sina_exposes_classified_old_date(tmp_path, monkeypatch):
    monkeypatch.setattr(
        daily, "decode_sina_rows", lambda *args: frame([{"date": "2026-11-28", "close": "1.2"}]),
    )
    transport = Transport([Response(200)])
    with pytest.raises(daily.SourceNotReady, match="OLDER_THAN_TARGET") as raised:
        daily.fetch_sina(tmp_path, "510300", TARGET, transport, 0)
    assert raised.value.reason == "OLDER_THAN_TARGET"
    assert raised.value.last_date == "2026-11-28"
    assert transport.calls == 1


def test_network_error_is_classified(tmp_path):
    outcome = daily.request_sina_once(
        tmp_path, "510300", TARGET, Transport([requests.Timeout("slow")]),
    )
    assert outcome.reason == "NETWORK_TIMEOUT"
    assert outcome.temporary is True
    with pytest.raises(daily.TemporarySource) as raised:
        daily.fetch_sina(tmp_path, "510300", TARGET,
                         Transport([requests.Timeout("slow"), requests.Timeout("slow")]), 0)
    assert raised.value.reason == "NETWORK_TIMEOUT"


def test_probe_zero_of_six_waits_then_rotates(tmp_path, monkeypatch):
    requests_seen = []

    def old(out, code, target, transport):
        requests_seen.append(code)
        return daily.SinaOutcome(code, "OLDER_THAN_TARGET", last_date="2026-11-28")

    monkeypatch.setattr(daily, "request_sina_once", old)
    monkeypatch.setattr(daily.time, "sleep", lambda _: None)
    codes = daily.cohort_codes()
    first = daily.probe_sina_ready(tmp_path / "out", tmp_path / "spot", codes, TARGET,
                                   None, 0, "attempt-1")
    assert first["status"] == "WAIT" and first["ready"] == 0
    assert first["requested"] == 6 and first["sample_size"] == 6
    assert first["label"] == "新浪抽查 0/6 · 等待"
    assert not list((tmp_path / "spot").glob("*.parquet")) if (tmp_path / "spot").exists() else True
    second = daily.probe_sina_ready(tmp_path / "out", tmp_path / "spot", codes, TARGET,
                                    None, 0, "attempt-2")
    assert second["panel"] != first["panel"]
    assert set(daily.SINA_PROBE_FIXED) <= set(second["panel"])
    assert len(requests_seen) == 12


def test_probe_any_hit_keeps_checkpoint_and_proceeds(tmp_path):
    valid = pd.DataFrame([{
        "fund_code": "510300", "date": TARGET, "close": "4.200", "price_provider": "sina",
        "price_endpoint": "fund_etf_hist_sina", "series_price_basis": "unadjusted",
    }])

    def sample(out, code, target, transport):
        if code == "510300":
            return daily.SinaOutcome(code, "TARGET_PRESENT", frame=valid, capture={"file": "x"})
        return daily.SinaOutcome(code, "OLDER_THAN_TARGET", last_date="2026-11-28")

    original = daily.request_sina_once
    daily.request_sina_once = sample
    try:
        summary = daily.probe_sina_ready(tmp_path / "out", tmp_path / "spot",
                                          daily.cohort_codes(), TARGET, None, 0, "attempt-1")
    finally:
        daily.request_sina_once = original
    assert summary["status"] == "PROCEED" and summary["ready"] == 1
    assert (tmp_path / "spot/510300.parquet").is_file()
    assert daily.has_ready_spot_checkpoint(tmp_path / "spot", ["510300"], TARGET)
    assert not (tmp_path / "spot/588000.parquet").exists()


def test_probe_429_after_a_hit_keeps_checkpoint_but_never_proceeds(tmp_path, monkeypatch):
    calls = []

    def sample(out, code, target, transport):
        calls.append(code)
        if len(calls) == 1:
            valid = pd.DataFrame([{
                "fund_code": code, "date": TARGET, "close": "4.200",
                "price_provider": "sina", "price_endpoint": "fund_etf_hist_sina",
                "series_price_basis": "unadjusted",
            }])
            return daily.SinaOutcome(code, "TARGET_PRESENT", frame=valid, capture={"file": "x"})
        return daily.SinaOutcome(code, "HTTP_429", http_status=429, temporary=True,
                                 retry_after=12)

    monkeypatch.setattr(daily, "request_sina_once", sample)
    monkeypatch.setattr(daily.time, "sleep", lambda _: None)
    summary = daily.probe_sina_ready(
        tmp_path / "out", tmp_path / "spot", daily.cohort_codes(), TARGET,
        None, 0, "attempt-1",
    )
    assert summary["status"] == "THROTTLED"
    assert summary["ready"] == 1 and summary["requested"] == 2
    assert summary["stopped_reason"] == "HTTP_429"
    assert summary["label"] == "新浪抽查 1/6 · 限流等待"
    assert len(calls) == 2
    assert daily.has_ready_spot_checkpoint(tmp_path / "spot", [calls[0]], TARGET)


def test_valid_checkpoint_skips_probe_and_stale_checkpoint_does_not(tmp_path):
    valid = pd.DataFrame([{
        "fund_code": "510300", "date": TARGET, "close": "4.200", "price_provider": "sina",
        "price_endpoint": "fund_etf_hist_sina", "series_price_basis": "unadjusted",
    }])
    daily.write_spot_checkpoint(tmp_path, "510300", valid, None, TARGET)
    assert daily.has_ready_spot_checkpoint(tmp_path, ["510300", "588000"], TARGET)
    assert not daily.has_ready_spot_checkpoint(tmp_path, ["510300"], "2026-12-02")


def test_collect_spot_reports_classified_gap_after_checkpoint(tmp_path, monkeypatch):
    valid = pd.DataFrame([{
        "fund_code": "510300", "date": TARGET, "close": "4.200", "price_provider": "sina",
        "price_endpoint": "fund_etf_hist_sina", "series_price_basis": "unadjusted",
    }])
    daily.write_spot_checkpoint(tmp_path, "510300", valid, None, TARGET)

    def missing(code, target):
        raise daily.SourceNotReady(f"{code}: missing")

    def fetch(out, code, target, transport, interval):
        exc = daily.SourceNotReady(f"{code}: OLDER_THAN_TARGET")
        exc.reason = "OLDER_THAN_TARGET"
        raise exc

    monkeypatch.setattr(daily, "fetch_sina", fetch)
    with pytest.raises(daily.SourceNotReady) as raised:
        daily.collect_spot(tmp_path, ["510300", "588000"], TARGET,
                           daily.RequestBudget(None, None, False), 0)
    assert raised.value.reason == "SINA_TARGET_MISSING"
    assert raised.value.diagnostics == {"588000": "OLDER_THAN_TARGET"}
    assert daily.has_ready_spot_checkpoint(tmp_path, ["510300"], TARGET)


def test_run_version_probe_wait_skips_tencent_and_official(tmp_path, monkeypatch):
    from datetime import date

    calendar = daily.SessionCalendar.load(daily.CALENDAR)
    previous, target = date(2026, 11, 27), date(2026, 11, 30)
    (tmp_path / "captures").mkdir()
    args = SimpleNamespace(
        review_from=None, interval=0, reuse_capture=None, spot_capture=None,
        price_review=None, event_resolutions=None,
    )
    manifest = {"instruments": [
        {"provider_symbol": "510300.SH", "source_window_start": "2026-11-20"},
    ]}
    monkeypatch.setattr(daily, "read_parent", lambda _: (previous, manifest, {}, {}))
    monkeypatch.setattr(daily, "base_evidence", lambda: (
        [{"code": "510300", "provider_symbol": "510300.SH"}], {},
    ))
    summary = {"ready": 0, "label": "新浪抽查 0/6 · 等待", "panel": ["510300"]}
    monkeypatch.setattr(daily, "probe_sina_ready", lambda *a: summary)
    monkeypatch.setattr(daily, "capture_prices",
                        lambda *a: pytest.fail("Tencent must not run while probing waits"))
    monkeypatch.setattr(daily, "capture_official",
                        lambda *a: pytest.fail("official sources must not run while probing waits"))
    transport = daily.RequestBudget(None, None, False)
    with pytest.raises(daily.ProbeWait) as raised:
        daily.run_version(tmp_path, target, tmp_path, calendar, args, transport)
    assert raised.value.probe == summary
    assert transport.used == 0
    assert (tmp_path / "captures/20261130/20261127/probe").exists() is False


def test_run_version_throttled_probe_skips_full_collection(tmp_path, monkeypatch):
    from datetime import date

    calendar = daily.SessionCalendar.load(daily.CALENDAR)
    previous, target = date(2026, 11, 27), date(2026, 11, 30)
    (tmp_path / "captures").mkdir()
    args = SimpleNamespace(
        review_from=None, interval=0, reuse_capture=None, spot_capture=None,
        price_review=None, event_resolutions=None,
    )
    manifest = {"instruments": [
        {"provider_symbol": "510300.SH", "source_window_start": "2026-11-20"},
    ]}
    monkeypatch.setattr(daily, "read_parent", lambda _: (previous, manifest, {}, {}))
    monkeypatch.setattr(daily, "base_evidence", lambda: (
        [{"code": "510300", "provider_symbol": "510300.SH"}], {},
    ))
    summary = {"status": "THROTTLED", "ready": 1, "label": "新浪抽查 1/6 · 限流等待",
               "panel": ["510300"], "stopped_reason": "HTTP_429"}
    monkeypatch.setattr(daily, "probe_sina_ready", lambda *a: summary)
    monkeypatch.setattr(daily, "collect_spot",
                        lambda *a: pytest.fail("a 429 probe must not unlock full collection"))
    monkeypatch.setattr(daily, "capture_prices",
                        lambda *a: pytest.fail("Tencent must not run after throttled probe"))
    monkeypatch.setattr(daily, "capture_official",
                        lambda *a: pytest.fail("official sources must not run after throttled probe"))
    transport = daily.RequestBudget(None, None, False)
    with pytest.raises(daily.ProbeWait) as raised:
        daily.run_version(tmp_path, target, tmp_path, calendar, args, transport)
    assert raised.value.probe == summary
    assert transport.used == 0
