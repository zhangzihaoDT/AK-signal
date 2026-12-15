#!/usr/bin/env python3
"""ETF Risk Calculator: input an ETF code and return ETF Risk Profile V1.3 metrics."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.research.etf_risk_calculator import (  # noqa: E402
    DEFAULT_LOOKBACK_YEARS,
    calculate_etf,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--code', required=True, help='six-digit ETF code, e.g. 510300 or 510300.SH')
    parser.add_argument('--as-of', help='target trade date YYYY-MM-DD; defaults to latest asset date')
    parser.add_argument('--lookback-years', type=int, default=None,
                        help=f'lookback natural years (default {DEFAULT_LOOKBACK_YEARS})')
    parser.add_argument('--full-history', action='store_true',
                        help='use all available adjusted history instead of the default lookback')
    parser.add_argument('--asset-manifest', type=Path,
                        help='explicit adjusted-asset manifest path; defaults to latest published asset')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    lookback_years = (
        None if args.full_history
        else (args.lookback_years if args.lookback_years is not None
              else DEFAULT_LOOKBACK_YEARS)
    )
    try:
        result = calculate_etf(
            args.code,
            as_of=args.as_of,
            lookback_years=lookback_years,
            asset_manifest=args.asset_manifest,
        )
        output = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(output, encoding='utf-8')
        else:
            print(output, end='')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(2, f'error: {exc}\n')


if __name__ == '__main__':
    main()
