#!/usr/bin/env python3
"""Compatibility CLI for the archived ETF adjusted-price manifest builder."""
import argparse
from pathlib import Path

from src.market_facts.etf_adjusted_build import (
    ENDPOINT, BASIS, METHOD, SHANGHAI, atomic_write, build, digest, read_segment, write_csv,
)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("--calendar", type=Path, default=Path("config/market_calendars/XSHG.json"))
    args = parser.parse_args()
    build(args.batch, args.calendar)
