"""Compatibility wrapper for the 159611 pilot.

The reusable implementation is now in ``src.market_facts.etf_adjusted``.
Prefer the generic CLI:

    python -m src.market_facts.etf_adjusted.lifecycle.cli run --code 159611
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.market_facts.etf_adjusted import run_backfill  # noqa: E402


def build_pilot(root: Path = ROOT):
    """Run the 159611 pilot through the generic asset lifecycle engine."""
    root = Path(root)
    return run_backfill(
        "159611.SZ",
        target="2026-12-14",
        root=root,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    receipt = build_pilot(args.root)
    print(json.dumps({
        "status": receipt["status"],
        "symbol": receipt["symbol"],
        "price_rows": receipt["price_rows"],
        "first_trade_date": receipt["first_trade_date"],
        "last_trade_date": receipt["last_trade_date"],
        "corporate_action_history_coverage": receipt["corporate_action_history_coverage"],
        "full_history_status": receipt["full_history_status"],
        "candidate": receipt["candidate"],
        "audit_directory": receipt["audit_directory"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
