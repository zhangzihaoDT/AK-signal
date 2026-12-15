"""Deterministic independent ETF close adjustment engine.

The engine consumes observed raw closes and verified corporate-action facts.
It never fetches prices, interprets disclosures, or publishes assets.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction

TICK = Decimal("0.001")


@dataclass(frozen=True)
class Action:
    effective: str
    previous_session: str
    kind: str
    amount: Decimal


def active_actions(raw, actions, anchor):
    if date.fromisoformat(anchor).isoformat() != anchor or anchor not in raw:
        raise ValueError("anchor must be an observed session")
    for day, price in raw.items():
        if date.fromisoformat(day).isoformat() != day or not price.is_finite() or price <= 0:
            raise ValueError("invalid raw close")
    active = sorted((action for action in actions if action.effective <= anchor),
                    key=lambda action: action.effective)
    for action in active:
        if (action.previous_session not in raw or action.effective not in raw
                or action.previous_session >= action.effective
                or not action.amount.is_finite() or action.amount <= 0):
            raise ValueError("event lacks an observed effective/pre-event price or valid terms")
        if any(action.previous_session < day < action.effective for day in raw):
            raise ValueError("previous session is not the last observed close before the event")
    return active


def adjust(raw, actions, anchor):
    """Apply exact proportional factors only to observed sessions before each event."""
    active = active_actions(raw, actions, anchor)
    if len({action.effective for action in active}) != len(active):
        raise ValueError("same-day actions require a verified joint rule")
    factors = {}
    for action in active:
        amount = Fraction(action.amount)
        previous = Fraction(raw[action.previous_session])
        if action.kind == "cash" and amount < previous:
            factors[action.effective] = (previous - amount) / previous
        elif action.kind == "split":
            factors[action.effective] = 1 / amount
        else:
            raise ValueError("unsupported event terms")
    result = {}
    cumulative = Fraction(1)
    for day in sorted((day for day in raw if day <= anchor), reverse=True):
        result[day] = (Fraction(raw[day]) * cumulative, cumulative)
        cumulative *= factors.get(day, 1)
    return result, factors


def adjust_affine(raw, actions, anchor, *, same_day_order=None):
    """Apply fixed cash and split factors. A joint rule must specify cash units by order."""
    groups = {}
    for action in active_actions(raw, actions, anchor):
        group = groups.setdefault(action.effective, {})
        if action.kind not in {"cash", "split"} or action.kind in group:
            raise ValueError("unsupported or duplicate corporate action")
        group[action.kind] = Fraction(action.amount)
    order = same_day_order or {}
    if set(order) != {day for day, group in groups.items() if len(group) > 1}:
        raise ValueError("same-day actions require a verified joint rule")
    if any(len(rule) != 2 or set(rule) != {"cash", "split"} for rule in order.values()):
        raise ValueError("invalid same-day joint rule")
    multiplier, offset = Fraction(1), Fraction(0)
    result = {}
    for day in sorted((day for day in raw if day <= anchor), reverse=True):
        price = Fraction(raw[day]) * multiplier + offset
        if price <= 0:
            raise ValueError("non-positive adjusted close")
        result[day] = (price, multiplier, offset)
        group = groups.get(day, {})
        # Compose the later transform with this day's inverse traversal.
        for kind in reversed(order.get(day, tuple(group))):
            if kind == "cash":
                offset -= multiplier * group[kind]
            else:
                multiplier /= group[kind]
    return result


def decimal_value(value):
    with localcontext() as context:
        context.prec = 38
        return Decimal(value.numerator) / Decimal(value.denominator)


def additive_cash(raw, actions, anchor):
    """Sensitivity check for cash-only histories on an affine, equal-yuan basis."""
    offsets = {action.effective: Fraction(action.amount) for action in actions}
    offset = Fraction(0)
    result = {}
    for day in sorted((day for day in raw if day <= anchor), reverse=True):
        result[day] = decimal_value(Fraction(raw[day]) - offset)
        offset += offsets.get(day, 0)
    return result


def compare(engine, ref, anchor):
    days = engine.keys() & ref.keys()
    errors = {day: abs(engine[day] - ref[day]) for day in days}
    rounded = {day: engine[day].quantize(TICK, rounding=ROUND_HALF_UP) for day in days}
    ratio = engine[anchor] / ref[anchor] if anchor in ref else None
    rebased_errors = {day: abs(engine[day] - ref[day] * ratio) for day in days} if ratio else {}
    return {
        "status": "COMPARED" if days else "UNAVAILABLE",
        "overlap": len(days), "exact_unrounded": sum(value == 0 for value in errors.values()),
        "exact_after_tick_rounding": sum(rounded[day] == ref[day] for day in days),
        "within_half_tick": sum(value <= TICK / 2 for value in errors.values()),
        "max_abs_difference": str(max(errors.values())) if errors else None,
        "missing_reference_dates": sorted(engine.keys() - ref.keys()),
        "reference_only_dates": sorted(ref.keys() - engine.keys()),
        "anchor_close": str(ref[anchor]) if anchor in ref else None,
        "anchor_matches": anchor in ref and engine[anchor] == ref[anchor],
        "anchor_scale_to_engine": str(ratio) if ratio else None,
        "max_anchor_rebased_abs_difference": str(max(rebased_errors.values())) if rebased_errors else None,
        "anchor_rebased_within_half_tick": sum(value <= TICK / 2 for value in rebased_errors.values()),
    }


__all__ = [
    "Action",
    "TICK",
    "active_actions",
    "additive_cash",
    "adjust",
    "adjust_affine",
    "compare",
    "decimal_value",
]
