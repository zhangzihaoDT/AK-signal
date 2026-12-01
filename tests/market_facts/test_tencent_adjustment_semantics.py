from decimal import Decimal

from scripts.validation.validate_tencent_adjustment import compare_day


def test_three_matching_requests_and_reference_do_not_confirm_adjustment_basis():
    day = "2026-11-27"
    close = {day: Decimal("1.234")}
    repeat = {mode: {"day": close} for mode in ("raw", "qfq", "hfq")}

    counts, conflicts = compare_day(close, repeat, close)

    assert counts["three_requests_and_longbridge_same_close"] == 1
    assert counts["VERIFIED_EQUIVALENT"] == 0
    assert counts["UNCONFIRMED"] == 1
    assert conflicts == {}


def test_explicit_qfq_difference_and_raw_difference_are_preserved():
    day = "2026-11-27"
    close = {day: Decimal("1.234")}
    repeat = {"raw": {"day": {day: Decimal("1.237")}},
              "qfq": {"qfqday": {day: Decimal("1.231")}},
              "hfq": {"hfqday": {day: Decimal("2.000")}}}

    counts, conflicts = compare_day(close, repeat, {})

    assert counts["PRICE_CONFLICT"] == 1
    assert counts["differs_from_hfq_request"] == 1
    assert conflicts[day] == {"v1_day": "1.234", "raw_day": "1.237", "explicit_qfq": "1.231"}


def test_hfq_difference_alone_does_not_establish_qfq_price_conflict():
    day = "2026-11-27"
    close = {day: Decimal("1.234")}
    repeat = {"raw": {"day": close}, "qfq": {"day": close},
              "hfq": {"hfqday": {day: Decimal("2.000")}}}

    counts, conflicts = compare_day(close, repeat, {})

    assert counts["differs_from_hfq_request"] == 1
    assert counts["PRICE_CONFLICT"] == 0
    assert counts["UNCONFIRMED"] == 1
    assert conflicts == {}
