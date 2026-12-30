"""Read-only AKsignal V2.1.1 Sina capture audit. Outputs JSON, never runs the pipeline."""
import argparse
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

SH = ZoneInfo("Asia/Shanghai")
BASE = Path.home() / "Documents/github/AKsignal/data/sources/etf_adjusted/v1.1/watchlist_daily_750k"
SYMBOL = re.compile(r"(?:sh|sz)[0-9]{6}")
HEADER = re.compile(r'\s*(?:var\s+)?KLC_K(?:L|2)_([a-z0-9]+)\s*=\s*"([^"]*)"')
PANEL = ("510300", "588000", "513330", "159915", "159530", "159941")


def local_time(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("Timestamp lacks timezone")
    return dt.astimezone(SH)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def make_decoder():
    import pandas as pd
    from akshare.fund.fund_etf_sina import hk_js_decode, py_mini_racer
    # As in fetch_sina, execute only the installed decoder. Captured JS is never executed.
    def decode(payload):
        vm = py_mini_racer.MiniRacer()
        vm.eval(hk_js_decode)
        rows = pd.DataFrame(vm.call("d", payload))
        if rows.empty:
            return []
        days = pd.to_datetime(rows["date"], errors="raise").dt.date
        if days.isna().any():
            raise ValueError("missing date")
        return [(day.isoformat(), close) for day, close in zip(days, rows["close"])]
    return decode


def inspect_raw(folder, meta, code, target, decode):
    symbol = ("sh" if code.startswith(("5", "6")) else "sz") + code
    digest = meta["sha256"]
    if (not re.fullmatch("[0-9a-f]{64}", digest) or meta["provider_symbol"] != symbol
            or meta["file"] != f"raw/{code}-{digest}.js"):
        return "METADATA_MISMATCH", None
    raw = folder / f"{code}-{digest}.js"
    if raw.is_symlink() or not raw.is_file():
        return "RAW_UNAVAILABLE", None
    body = raw.read_bytes()
    if sha256(body).hexdigest() != digest:
        return "DIGEST_MISMATCH", None
    if meta["http_status"] != 200:
        return "HTTP_" + str(meta["http_status"]), None
    header = HEADER.match(body.decode("utf-8", errors="replace"))
    if header is None or header[1] != symbol:
        return "ENVELOPE_MISMATCH", None
    if decode is None:
        return "HTTP_200_NOT_DECODED", None
    try:
        rows = decode(header[2])
        if not rows:
            return "EMPTY_ROWS", None
        last = max(day for day, _ in rows)
        found = [c for day, c in rows if day == target]
        if not found:
            return ("OLDER_THAN_TARGET" if last < target else "TARGET_GAP"), last
        if len(found) > 1:
            return "DUPLICATE_TARGET", last
        try:
            val = Decimal(str(found[0]))
        except InvalidOperation:
            return "INVALID_CLOSE", last
        return ("TARGET_PRESENT" if val.is_finite() and val > 0 else "INVALID_CLOSE"), last
    except Exception as exc:
        return "DECODE_OR_SCHEMA_" + type(exc).__name__, None


def audit(state, target, decode):
    issues = Counter()
    attempts = []
    for path in sorted((state / "runs" / target).glob("*.json")):
        try:
            if path.is_symlink():
                raise ValueError("invalid receipt path")
            run = read_json(path)
            a = run["attempt"]
            start, end = local_time(a["started_at"]), local_time(a["finished_at"])
            if run["target"] != target or end < start or a["id"] != path.stem:
                raise ValueError("inconsistent run")
            stages = [item["stage"] for item in a.get("stages", [])]
            info = dict(attempt=path.stem, started_sh=start.isoformat(), finished_sh=end.isoformat(),
                        status=run.get("status"), failure=run.get("failure_class"),
                        runtime_sha=run.get("runtime_sha"), stages=stages,
                        total_requests_all_sources=run.get("network_requests_budgeted"),
                        official_159530_temporary="159530.SZ: official index temporarily unavailable"
                        in str(run.get("error", "")))
            attempts.append((start, end, info, []))
        except (OSError, ValueError, TypeError, KeyError):
            issues["invalid_run_receipts"] += 1
    attempts.sort(key=lambda a: a[0])
    root = state / "captures" / target.replace("-", "")
    for path in sorted(root.glob("*/sina/raw/*.json")):
        try:
            if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink() or root.is_symlink():
                raise ValueError("invalid capture path")
            meta = read_json(path)
            symbol = meta["provider_symbol"]
            if not SYMBOL.fullmatch(symbol) or not path.name.startswith(symbol[2:] + "-"):
                raise ValueError("bad symbol")
            # Raw receipts have second precision. Never guess between overlapping runs.
            ts = local_time(meta["fetched_at"])
            match = [a for a in attempts if a[0].replace(microsecond=0) <= ts <= a[1]]
            if len(match) != 1:
                issues["ambiguous_or_unassigned_http_records"] += 1
                continue
            code = symbol[2:]
            reason, last = inspect_raw(path.parent, meta, code, target, decode)
            match[0][3].append((code, ts, str(meta["http_status"]), reason, last, meta["sha256"]))
        except (OSError, ValueError, KeyError, TypeError):
            issues["invalid_capture_receipts"] += 1

    result = []
    prev = {}
    for _, _, info, events in attempts:
        by_code = defaultdict(list)
        for code, ts, status, reason, last, digest in events:
            by_code[code].append((ts, reason, last, digest))
        final = {}
        for code, records in by_code.items():
            latest = max(t[0] for t in records)
            at_time = set(t[1:] for t in records if t[0] == latest)
            final[code] = at_time.pop() if len(at_time) == 1 else ("SAME_SECOND_AMBIGUOUS", None, None)
        comparable = [c for c in prev.keys() & final.keys() if prev[c][2] and final[c][2]]
        info.update(sina_http_records=len(events), sina_unique_codes_with_http=len(final),
                    all_http_statuses=dict(Counter(e[2] for e in events)),
                    last_response_per_code=dict(Counter(r[0] for r in final.values())),
                    max_decoded_dates=dict(Counter(r[1] for r in final.values() if r[1])),
                    panel={c: list(final[c][:2]) for c in PANEL if c in final},
                    compared_with_previous_run=dict(
                        comparable_codes=len(comparable),
                        changed_body=sum(prev[c][2] != final[c][2] for c in comparable),
                        old_to_target=sum(prev[c][0] == "OLDER_THAN_TARGET" and
                                          final[c][0] == "TARGET_PRESENT" for c in comparable)))
        result.append(info)
        prev = final
    if not attempts:
        issues["no_usable_run_receipts"] += 1
    return dict(target=target, runs=result, warnings=dict(issues))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=BASE)
    parser.add_argument("--metadata-only", action="store_true", help="Skip K-line decoding")
    parser.add_argument("dates", nargs="*", default=["2026-12-28", "2026-12-29"], type=date.fromisoformat)
    args = parser.parse_args()
    if not all((args.state / name).is_dir() for name in ("runs", "captures")):
        parser.error("Expected a watchlist state directory with runs/ and captures/. Use --state.")
    decode, mode = None, "metadata-only"
    if not args.metadata_only:
        try:
            decode = make_decoder()
            mode = f"akshare {version('akshare')}, pandas {version('pandas')}"
        except Exception as exc:
            mode = f"metadata-only ({type(exc).__name__} loading decoder)"
            decode = None
    days = [date.fromisoformat(d) if isinstance(d, str) else d for d in args.dates]
    report = dict(decoder=mode, scope="Sina HTTP receipts only. No request or cached row is inferred.",
                  dates=[audit(args.state, d.isoformat(), decode) for d in days])
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    def offline(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
            raise RuntimeError("offline archive audit")
    sys.addaudithook(offline)
    main()
