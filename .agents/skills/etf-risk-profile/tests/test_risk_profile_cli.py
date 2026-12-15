import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from src.common.indicators import risk_profile as shared  # noqa: E402

SCRIPT = ROOT / '.agents/skills/etf-risk-profile/scripts/calculate.py'
SPEC = importlib.util.spec_from_file_location("etf_risk_profile_cli", SCRIPT)
script = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(script)


class RiskProfileCliCompatibilityTests(unittest.TestCase):
    def test_wrapper_reexports_shared_operator(self):
        self.assertIs(script.calculate, shared.calculate)
        self.assertIs(script.scan, shared.scan)
        self.assertIs(script.day, shared.day)
        self.assertIs(script.minus_years, shared.minus_years)
        self.assertEqual(script.ENGINE_VERSION, shared.ENGINE_VERSION)
        self.assertEqual(script.PROFILE_VERSION, shared.PROFILE_VERSION)
        self.assertEqual(script.HPLR_HORIZON_DAYS, 40)
        self.assertEqual(script.HPLR_HORIZON_DAYS, shared.HPLR_HORIZON_DAYS)


if __name__ == '__main__':
    unittest.main()
