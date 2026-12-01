from decimal import Decimal
from fractions import Fraction

import pytest

from scripts.validation.etf_adjustment_engine import Action, additive_cash, adjust, compare


def test_factors_apply_only_before_effective_sessions_and_compound_exactly():
    raw = {day: Decimal(close) for day, close in {
        "2026-07-13": "9", "2026-07-14": "6",
        "2026-07-15": "4", "2026-07-16": "2",
        "2026-07-17": "8",
    }.items()}
    actions = [Action("2026-07-15", "2026-07-14", "cash", Decimal("1")),
               Action("2026-07-16", "2026-07-15", "split", Decimal("2")),
               Action("2026-07-17", "2026-07-16", "cash", Decimal("1"))]

    result, factors = adjust(raw, actions, "2026-07-16")

    assert factors == {"2026-07-15": Fraction(5, 6), "2026-07-16": Fraction(1, 2)}
    assert result["2026-07-13"] == (Fraction(15, 4), Fraction(5, 12))
    assert result["2026-07-15"] == (Fraction(2), Fraction(1, 2))
    assert result["2026-07-16"] == (Fraction(2), Fraction(1))
    assert "2026-07-17" not in result


def test_missing_pre_event_price_is_rejected_without_filling():
    raw = {"2026-07-15": Decimal("4")}
    action = Action("2026-07-15", "2026-07-14", "cash", Decimal("1"))
    with pytest.raises(ValueError, match="pre-event price"):
        adjust(raw, [action], "2026-07-15")
    with pytest.raises(ValueError, match="anchor"):
        adjust(raw, [], "2026-07-16")


def test_additive_cash_offsets_preserve_anchor_and_compare_rounding():
    raw = {"2026-07-13": Decimal("1.010"), "2026-07-14": Decimal("1.012"),
           "2026-07-15": Decimal("1.003")}
    actions = [Action("2026-07-14", "2026-07-13", "cash", Decimal("0.0015")),
               Action("2026-07-15", "2026-07-14", "cash", Decimal("0.002"))]
    adjusted = additive_cash(raw, actions, "2026-07-15")
    assert adjusted == {"2026-07-15": Decimal("1.003"), "2026-07-14": Decimal("1.010"),
                        "2026-07-13": Decimal("1.0065")}
    ref = {**adjusted, "2026-07-13": Decimal("1.007")}
    stats = compare(adjusted, ref, "2026-07-15")
    assert stats["exact_unrounded"] == 2
    assert stats["exact_after_tick_rounding"] == stats["within_half_tick"] == 3


def test_no_action_control_preserves_all_observed_prices():
    raw = {"2026-07-13": Decimal("1.100"), "2026-07-15": Decimal("1.031")}
    result, factors = adjust(raw, [], "2026-07-15")
    assert factors == {}
    assert {day: price for day, (price, _) in result.items()} == raw
    assert all(factor == 1 for _, factor in result.values())


def test_affine_joint_order_and_later_cash_are_composed_exactly():
    from scripts.validation.etf_adjustment_engine import adjust_affine

    raw = {"2024-11-29": Decimal("6.159"), "2024-12-02": Decimal("2.374"),
           "2025-12-05": Decimal("2.400"), "2025-12-08": Decimal("2.360")}
    actions = [Action("2024-12-02", "2024-11-29", "split", Decimal("2.5")),
               Action("2024-12-02", "2024-11-29", "cash", Decimal("0.1292")),
               Action("2025-12-08", "2025-12-05", "cash", Decimal("0.0376"))]
    anchor = "2025-12-08"
    correct = adjust_affine(raw, actions, anchor, same_day_order={"2024-12-02": ("split", "cash")})
    reversed_order = adjust_affine(raw, actions, anchor, same_day_order={"2024-12-02": ("cash", "split")})
    assert correct["2024-11-29"] == (Fraction("2.2968"), Fraction("0.4"), Fraction("-0.1668"))
    assert reversed_order["2024-11-29"][0] == Fraction("2.37432")
    assert correct[anchor] == (Fraction("2.36"), Fraction(1), Fraction(0))
    with pytest.raises(ValueError, match="joint rule"):
        adjust_affine(raw, actions, anchor)


def test_later_split_scales_earlier_cash_offset():
    from scripts.validation.etf_adjustment_engine import adjust_affine

    raw = {"2026-07-13": Decimal("8"), "2026-07-14": Decimal("6"), "2026-07-15": Decimal("3")}
    actions = [Action("2026-07-14", "2026-07-13", "cash", Decimal("2")),
               Action("2026-07-15", "2026-07-14", "split", Decimal("2"))]
    assert adjust_affine(raw, actions, "2026-07-15")["2026-07-13"] == (
        Fraction(3), Fraction(1, 2), Fraction(-1))
