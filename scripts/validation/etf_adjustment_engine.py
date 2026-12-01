"""V0.1 research: explicitly anchored, independently calculated ETF closes."""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction
import importlib.util
import json
from pathlib import Path
import re

from scripts.validation.validate_tencent_adjustment import OUT as SEMANTICS, V1, response_rows
from scripts.validation.validate_tencent_etf import EVENT_AUDIT, PILOT, closes, digest, read_json, verify, write_json
from src.market_facts.etf_adjusted_build import write_csv

OUT = Path("data/audits/etf_adjustment_engine/v0.1/20261130")
HPR = Path(".agents/skills/historical-payoff-ratio/scripts/calculate.py")
TICK = Decimal("0.001")
ANCHOR = "2026-11-30"
OFFICIAL = {
    "159221.SZ": ("cash", "0.0074", "159221.SZ.notice.pdf"),
    "159545.SZ": ("cash", "0.014", "159545.SZ.notice.pdf"),
    "159581.SZ": ("cash", "0.004", "159581.SZ.notice.pdf"),
    "159650.SZ": ("cash", "0.5004", "159650.SZ.notice.alternate.pdf"),
    "159320.SZ": ("split", "3", "159320.SZ.notice.pdf"),
    "159327.SZ": ("split", "3", "159327.SZ.notice.pdf"),
    "159597.SZ": ("split", "3", "159597.SZ.notice.pdf"),
}
CONTROLS = ("158079.SZ", "158081.SZ", "158088.SZ")
SPLIT_WINDOWS = {
    "159320.SZ": ("2026-07-06", "2026-07-22"),
    "159327.SZ": ("2026-07-09", "2026-07-24"),
    "159597.SZ": ("2026-06-30", "2026-07-16"),
}
ACTION_TITLE = re.compile(r"分红|收益分配|份额折算|份额拆分|份额合并|基金份额拆分|基金份额合并")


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


def read_tencent(directory, transport, symbol, mode, field, start, end):
    result = {}
    captured = []
    for year in range(int(start[:4]), int(end[:4]) + 1):
        key = f"{symbol}.{year}"
        attempt = transport[key + (f".{mode}" if mode else "")][-1]
        if attempt["status"] != "OK":
            raise ValueError(f"unavailable response: {key}/{mode}")
        first, last = max(start, f"{year}-01-01"), min(end, f"{year}-12-31")
        fields = response_rows(directory, key, attempt, first, last)
        result.update(fields.get(field, {}))
        captured.append({"path": str(directory / attempt["response"]), "sha256": attempt["sha256"],
                         "fields": list(fields), "params": attempt["params"]})
    return result, captured


def load_hpr():
    spec = importlib.util.spec_from_file_location("aksignal_hpr_v141", HPR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.calculate


def check_ledger(directory, symbol, envelope, start, end):
    for item in (*envelope["archives"], *envelope["events"]):
        verify(directory / item["file"], item["sha256"])
    pages = [read_json(directory / item["file"]) for item in envelope["archives"]
             if item["file"].endswith(".json")]
    announcements = [row for page in pages for row in page["result"]["announcements"]]
    code = symbol.split(".")[0]
    intervals = {page["query"]["seDate"] for page in pages}
    if (not pages or intervals != {envelope["index_window"]}
            or any(page["query"]["pageNum"] != number for number, page in enumerate(pages, 1))
            or any(not page["query"]["stock"].startswith(f"{code},") for page in pages)
            or len({row["announcementId"] for row in announcements}) != len(announcements)
            or any(row["secCode"] != code for row in announcements)
            or len(announcements) != envelope["count"]
            or any(page["result"]["totalAnnouncement"] != len(announcements) for page in pages)
            or pages[-1]["result"]["hasMore"] is not False):
        raise ValueError(f"official disclosure pagination or identity mismatch: {symbol}")
    first, last = envelope["index_window"].split("~")
    expected = {row["announcementId"] for row in announcements if ACTION_TITLE.search(row["announcementTitle"])}
    parsed = {item["file"].split(".")[1] for item in envelope["events"]}
    if not first <= start <= end <= last or expected != parsed:
        raise ValueError(f"official action scope mismatch: {symbol}")


def audit_suspensions(out, semantic_receipt):
    previous = [row for row in semantic_receipt["gap_checks"]["results"]
                if row["status"] == "OFFICIAL_SUSPENSION_EVIDENCE_CONFLICT"]
    archive = out / "evidence"
    notices = read_json(archive / "extra_notices.json")
    names = {"159320.SZ": "159320.suspension.pdf", "159816.SZ": "159816.suspension.pdf",
             "159972.SZ": "159972.suspension.html"}
    if {row["symbol"] for row in previous} != names.keys():
        raise ValueError("unexpected suspension conflict scope")
    sina_dir = SEMANTICS / "sina_gap_checks"
    verify(sina_dir / "receipt.json", semantic_receipt["gap_checks"]["sina_receipt_sha256"])
    sina = read_json(sina_dir / "receipt.json")
    results = []
    for row in previous:
        symbol, day = row["symbol"], row["date"]
        notice = notices[names[symbol]]
        verify(archive / notice["file"], notice["sha256"])
        prices = []
        for summary in row["longbridge"]:
            raw_path = Path(summary["path"])
            verify(raw_path, summary["sha256"])
            raw = json.loads(read_json(raw_path)["content"][0]["text"])
            prices.extend({key: x[key] for key in ("timestamp", "open", "high", "low", "close",
                                                    "volume", "turnover", "trade_session")}
                          for x in raw if x["timestamp"].startswith(day))
        entry = sina[symbol]
        verify(sina_dir / entry["path"], entry["sha256"])
        if (len(prices) != 1 or Decimal(prices[0]["volume"]) <= 0
                or entry["window"][0] > day or entry["window"][1] < day
                or day in entry["dates"] or any(row["tencent_nearby"].values())
                or row["resume_date"] <= day):
            raise ValueError(f"suspension evidence changed: {symbol}")
        results.append({**row, "notice_archive": notice, "longbridge_sdk_bar": prices[0],
                        "sina_response_sha256": entry["sha256"],
                        "status": "UNRESOLVED_OFFICIAL_NOTICE_VS_LONG_BRIDGE_TRADE",
                        "used_for_gap_fill": False})
    path = out / "suspension_conflicts.json"
    write_json(path, {"results": results})
    return {"file": path.name, "sha256": digest(path), "count": len(results)}


def hpr_comparison(out, spec, anchor, engine, reference, calculate, label):
    shared = sorted(engine.keys() & reference.keys())
    if anchor not in shared:
        return {"status": "UNAVAILABLE", "common_sessions": len(shared)}
    left = out / f"{spec['provider_symbol']}.{label}.engine.hpr.csv"
    right = out / f"{spec['provider_symbol']}.{label}.reference.hpr.csv"
    rounded = out / f"{spec['provider_symbol']}.{label}.rounded.hpr.csv"
    write_csv(left, [("trade_date", "close"), *((d, engine[d]) for d in shared)])
    write_csv(right, [("trade_date", "close"), *((d, reference[d]) for d in shared)])
    write_csv(rounded, [("trade_date", "close"),
                       *((d, engine[d].quantize(TICK, rounding=ROUND_HALF_UP)) for d in shared)])
    contract = {**spec, "calendar_csv": str((PILOT / "sessions.csv").resolve()),
                "source_window_start": min(engine), "point_in_time_verified": False}
    captures = {}
    for name, path, source in (("engine", left, "aksignal_adjustment_poc"),
                               ("reference", right, label),
                               ("engine_at_quote_precision", rounded, "aksignal_adjustment_poc")):
        result = calculate({**contract, "prices_csv": str(path.resolve()), "source": source}, anchor)
        captures[name] = {key: result[key] for key in (
            "hpr", "calculation_status", "data_quality_status", "n_observations",
            "effective_window_start", "effective_window_end", "current_close",
            "window_high", "window_high_date", "window_low", "window_low_date")}
        captures[name].update(path=path.name, sha256=digest(path))
    ref_value = captures["reference"]["hpr"]
    for name in ("engine", "engine_at_quote_precision"):
        value = captures[name]["hpr"]
        captures[name]["delta_vs_reference"] = value - ref_value if value is not None and ref_value is not None else None
    return {"common_sessions": len(shared), **captures}


def run(out):
    out.mkdir(parents=True, exist_ok=True)
    prior = read_json(EVENT_AUDIT)
    manifest_path = PILOT / "manifest.json"
    verify(manifest_path, prior["candidate_manifest_sha256"])
    manifest = read_json(manifest_path)
    verify(PILOT / "sessions.csv", manifest["calendar"]["csv_sha256"])
    with (PILOT / "sessions.csv").open(newline="") as stream:
        sessions = [row["trade_date"] for row in csv.DictReader(stream)]
    previous_session = dict(zip(sessions[1:], sessions[:-1]))
    target = ANCHOR
    if manifest["as_of"] != target or manifest["completed_through"] != target:
        raise ValueError("P3.1 reference target changed")
    specs = {spec["provider_symbol"]: spec for spec in manifest["instruments"]}
    transport = read_json(V1 / "transport.json")
    v1_receipt = read_json(V1 / "receipt.json")
    verify(V1 / "transport.json", v1_receipt["transport_sha256"])
    semantic_receipt = read_json(SEMANTICS / "receipt.json")
    verify(SEMANTICS / "transport.json", semantic_receipt["transport_sha256"])
    raw_dir = out / "raw_tencent"
    wire = read_json(raw_dir / "transport.json")
    evidence_dir = EVENT_AUDIT.parent / "independent"
    evidence_root = out / "evidence"
    ledger_path = evidence_root / "approved_ledger.json"
    official_ledger = read_json(ledger_path)
    calculate = load_hpr()
    records = []
    for symbol in (*OFFICIAL, *CONTROLS):
        spec = specs[symbol]
        ref_path = PILOT / spec["prices_csv"]
        verify(ref_path, spec["prices_sha256"])
        lb = closes(ref_path, "trade_date")
        if symbol in official_ledger:
            evidence = official_ledger[symbol]
            start, anchor = evidence["start"], evidence["end"]
            if (start, anchor) != (spec["source_window_start"], target):
                raise ValueError(f"official evidence interval mismatch: {symbol}")
            check_ledger(evidence_root, symbol, evidence, start, anchor)
            actions = [Action(item["effective"], previous_session[item["effective"]],
                              item["kind"], Decimal(item["amount_per_share"]))
                       for item in evidence["events"] if start < item["effective"] <= anchor]
            if symbol in OFFICIAL:
                kind, amount, _ = OFFICIAL[symbol]
                if not any(action.kind == kind and action.amount == Decimal(amount)
                           and action.effective == prior["events"][symbol]["dates"][1]
                           for action in actions):
                    raise ValueError(f"P3.1 cash event absent from official ledger: {symbol}")
                raw, raw_sources = read_tencent(raw_dir, wire, symbol, "raw", "day", start, anchor)
            else:
                if symbol not in CONTROLS or actions:
                    raise ValueError(f"no-action control has a corporate action: {symbol}")
                control_transport = read_json(SEMANTICS / "transport.json")
                raw, raw_sources = read_tencent(SEMANTICS, control_transport, symbol, "raw", "day", start, anchor)
        elif symbol in OFFICIAL and OFFICIAL[symbol][0] == "split":
            event = prior["events"][symbol]
            before, effective = event["dates"]
            kind, amount, filename = OFFICIAL[symbol]
            previous_path = evidence_dir / f"{symbol}.tencent.json"
            old_raw = next(iter(read_json(previous_path)["data"].values()))["day"]
            # The acknowledged event capture bounds this single-event test.
            start, anchor = SPLIT_WINDOWS[symbol]
            path = evidence_dir / filename
            evidence = {"notice": event["evidence"], "local_notice": str(path), "notice_sha256": digest(path),
                        "archived_raw": str(previous_path), "archived_raw_sha256": digest(previous_path),
                        "previous_session": before, "effective": effective,
                        "kind": kind, "amount_per_share_or_new_to_old_ratio": amount,
                        "anchor": anchor, "start": start, "scope": "verified_event_window"}
            raw, raw_sources = read_tencent(raw_dir, wire, symbol, "raw", "day", start, anchor)
            if raw != {row[0]: Decimal(row[2]) for row in old_raw if start <= row[0] <= anchor}:
                raise ValueError(f"raw event archive mismatch: {symbol}")
            actions = [Action(effective, before, kind, Decimal(amount))]
        else:
            raise ValueError(f"missing official ledger: {symbol}")
        expected = {day for day in sessions if start <= day <= anchor}
        if not raw.keys() <= expected or any(action.previous_session != previous_session[action.effective]
                                              for action in actions):
            raise ValueError(f"prices or pre-event session disagree with the frozen calendar: {symbol}")
        values, factors = adjust(raw, actions, anchor)
        engine = {day: decimal_value(price) for day, (price, _) in values.items()}
        lb = {day: value for day, value in lb.items() if start <= day <= anchor}
        qfq, qfq_sources = read_tencent(V1, transport, symbol, "", "qfqday", start, anchor)
        additive = additive_cash(raw, actions, anchor) if actions and actions[0].kind == "cash" else None
        path = out / f"{symbol}.candidate.csv"
        write_csv(path, [("trade_date", "raw_close", "proportional_close", "cumulative_factor_exact",
                          "round_proportional", "cash_additive_close", "cumulative_cash_offset", "round_additive"),
                         *((day, raw[day], engine[day], str(values[day][1]),
                            engine[day].quantize(TICK, rounding=ROUND_HALF_UP),
                            additive[day] if additive else None,
                            raw[day] - additive[day] if additive else None,
                            additive[day].quantize(TICK, rounding=ROUND_HALF_UP) if additive else None)
                           for day in sorted(engine))])
        comparisons = {}
        for label, ref in (("longbridge", lb), ("tencent_explicit", qfq)):
            comparisons[label] = {"price": compare(engine, ref, anchor),
                                  "hpr": hpr_comparison(out, spec, anchor, engine, ref, calculate, label)}
            if additive is not None:
                comparisons[label]["cash_additive_price_sensitivity"] = compare(additive, ref, anchor)
                comparisons[label]["cash_additive_hpr_sensitivity"] = hpr_comparison(
                    out, spec, anchor, additive, ref, calculate, f"{label}_cash_additive")
        pair = []
        for action in actions:
            prices = {}
            for day in (action.previous_session, action.effective):
                prices[day] = {"raw": str(raw[day]), "adjusted": str(engine[day]),
                             "cash_additive": str(additive[day]) if additive else None,
                             "cumulative_factor_exact": str(values[day][1]),
                             "longbridge": str(lb[day]) if day in lb else None,
                             "tencent_explicit": str(qfq[day]) if day in qfq else None}
            pair.append({"effective": action.effective, "previous_session": action.previous_session,
                         "kind": action.kind, "term": str(action.amount), "prices": prices})
        records.append({"symbol": symbol, "anchor": anchor, "start": start, "observations": len(engine),
                        "expected_sessions": len(expected), "missing_raw_dates": sorted(expected - raw.keys()),
                        "candidate": {"file": path.name, "sha256": digest(path)},
                        "raw_sources": raw_sources, "tencent_reference_sources": qfq_sources,
                        "longbridge_reference_sha256": spec["prices_sha256"], "evidence": evidence,
                        "event_factors": {day: str(value) for day, value in factors.items()},
                        "event_prices": pair, "comparison": comparisons})
    conflicts = audit_suspensions(out, semantic_receipt)
    write_json(out / "receipt.json", {
        "version": "0.1", "status": "RESEARCH_ONLY",
        "cash_methods": ["proportional_ex_reference", "additive_cash_offset"], "price_tick": str(TICK),
        "hpr_engine_sha256": digest(HPR), "pilot_manifest_sha256": digest(manifest_path),
        "official_ledger_sha256": digest(ledger_path),
        "v1_receipt_sha256": digest(V1 / "receipt.json"), "event_evidence_sha256": digest(EVENT_AUDIT),
        "records": records, "suspension_conflicts": conflicts,
        "suspension_reference_sha256": digest(SEMANTICS / "receipt.json"),
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT)
    run(parser.parse_args().out)
