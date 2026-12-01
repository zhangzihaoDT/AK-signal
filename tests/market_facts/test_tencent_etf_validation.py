from decimal import Decimal
import json

import pytest

from scripts.validation.validate_tencent_etf import (
    decode,
    evidence,
    fetch,
    segment_rows,
    summarize,
)
from src.market_facts.etf_adjusted_collect import RequestBudget


def test_qfq_is_never_inferred_from_matching_day_or_hfq():
    day = "2026-11-30"
    raw = [[day, "1.20", "1.23"]]
    fields = {"day": raw, "hfqday": raw}
    body = "kline_dayqfq2026=" + json.dumps({"code": 0, "data": {"sz159221": fields}})
    response = decode(body, "sz159221")
    item = {"start": day, "end": day}
    reference = {day: Decimal("1.23")}
    by_field = {key: segment_rows(response.get(key, []), day, day)
                for key in ("day", "hfqday", "qfqday")}
    result = evidence(item, [day], by_field, reference)
    assert result["covered_sessions"] == result["fields"]["day"]["matches"] == 1
    assert result["qfq_sessions"] == 0
    assert result["qfq_missing_dates"] == [day]
    assert not result["qfq_matches_reference"]


def test_qfq_and_fallback_fields_stay_separate():
    first, last = "2026-11-27", "2026-11-30"
    payload = {"day": [[first, "2.10", "2.20"]], "qfqday": [[last, "1.10", "1.20"]]}
    body = "kline_dayqfq2026=" + json.dumps({"code": 0, "data": {"sz159221": payload}})
    fields = decode(body, "sz159221")
    by_field = {key: segment_rows(fields.get(key, []), first, last)
                for key in ("day", "hfqday", "qfqday")}
    result = evidence({"start": first, "end": last}, [first, last], by_field,
                      {first: Decimal("1.10"), last: Decimal("1.20")})
    assert result["covered_sessions"] == 2
    assert result["qfq_sessions"] == result["exact_qfq_closes"] == 1
    assert result["qfq_missing_dates"] == [first]
    assert not result["qfq_matches_reference"]


def test_http_access_limit_stops_without_retry(tmp_path):
    class LimitedSession:
        def get(self, url, *, params, timeout):
            class LimitedResponse:
                status_code = 429
                content = b"limited"
                headers = {"Retry-After": "60"}
                ok = False
            return LimitedResponse()

    (tmp_path / "raw").mkdir()
    transport = {}
    budget = RequestBudget(10, 0, 5)
    segment = {"id": "159221.SZ.2026", "symbol": "sz159221", "params": {}}
    assert fetch(tmp_path, LimitedSession(), budget, segment, 3, transport) is None
    assert budget.blocked() == "HTTP_429"
    assert budget.count == 1
    attempt, = transport[segment["id"]]
    assert attempt["retry_after"] == "60"
    assert (tmp_path / attempt["response"]).read_bytes() == b"limited"


def test_corrupt_cached_response_cannot_be_reused(tmp_path):
    (tmp_path / "response.txt").write_text("changed")
    segment = {"id": "159221.SZ.2026", "params": {}}
    transport = {segment["id"]: [{"status": "OK", "params": {},
                                 "response": "response.txt", "sha256": "bad"}]}
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        fetch(tmp_path, None, RequestBudget(0, 0, 1), segment, 1, transport)


def test_unattempted_symbols_stay_in_coverage_denominator():
    rows = [{"cohort": "stability", "status": "NOT_ATTEMPTED", "requests": [],
             "expected_sessions": 10}]
    result = summarize({"legacy": {}, "items": rows}, rows, {}, "HTTP_429")
    assert result["status"] == "REVIEW_REQUIRED"
    assert result["cohorts"]["stability"]["session_coverage"] == 0
