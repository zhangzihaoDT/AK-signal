import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from src.research import etf_risk_calculator  # noqa: E402

SCRIPT = ROOT / '.agents/skills/etf-risk-calculator/scripts/calculate.py'
SPEC = importlib.util.spec_from_file_location("etf_risk_calculator_cli", SCRIPT)
script = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(script)


class RiskCalculatorCliTests(unittest.TestCase):
    def test_wrapper_uses_shared_adapter_and_defaults(self):
        self.assertIs(script.calculate_etf, etf_risk_calculator.calculate_etf)
        self.assertEqual(script.DEFAULT_LOOKBACK_YEARS, 2)
        self.assertTrue(callable(script.main))


if __name__ == '__main__':
    unittest.main()
