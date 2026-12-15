#!/usr/bin/env python3
"""CLI compatibility wrapper for AKsignal's shared ETF Risk Profile operator."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.common.indicators.risk_profile import (  # noqa: E402
    ENGINE_VERSION,
    HPLR_HORIZON_DAYS,
    PROFILE_VERSION,
    calculate,
    day,
    minus_years,
    scan,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True, type=Path)
    parser.add_argument('--as-of')
    parser.add_argument('--lookback-years', type=int)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    try:
        manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
        result = scan(
            manifest,
            base_dir=args.manifest.parent,
            as_of=args.as_of,
            lookback_years=args.lookback_years,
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
