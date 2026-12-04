import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / '.agents/skills/historical-payoff-ratio/scripts'))

from calculate import calculate, day, minus_years, scan
from src.common.indicators.hpr import (
    calculate as shared_calculate,
    day as shared_day,
    minus_years as shared_minus_years,
    scan as shared_scan,
)


class HPRCliCompatibilityTests(unittest.TestCase):
    def test_wrapper_reexports_shared_operator(self):
        self.assertIs(calculate, shared_calculate)
        self.assertIs(scan, shared_scan)
        self.assertIs(day, shared_day)
        self.assertIs(minus_years, shared_minus_years)


if __name__ == '__main__':
    unittest.main()
