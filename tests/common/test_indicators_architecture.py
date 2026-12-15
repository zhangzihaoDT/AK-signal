import ast
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
INDICATORS = ROOT / "src/common/indicators"
FORBIDDEN = (
    "src.research",
    "src.observation",
    "src.etf_signal",
    "scripts",
    ".agents",
    "dashboards",
)


def _imported_modules(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
    return modules


def test_operators_do_not_depend_on_research_scripts_or_skills():
    violations = []
    for path in INDICATORS.glob("*.py"):
        for module in _imported_modules(path):
            if module.startswith(FORBIDDEN):
                violations.append(f"{path.name}: {module}")
    assert violations == []


def test_hpr_is_registered_with_its_public_contract():
    registry = yaml.safe_load((INDICATORS / "registry.yaml").read_text(encoding="utf-8"))
    operators = {row["id"]: row for row in registry["operators"]}

    assert registry["architecture"]["version"] == "1.0.0"
    hpr = operators["HPR"]
    assert hpr["status"] == "stable"
    assert hpr["module"] == "src.common.indicators.hpr"
    assert hpr["public_api"] == ["calculate", "scan"]
    assert hpr["algorithm_version"] == "1.4.1"
    assert hpr["input_contract"]["version"] == "1.0.0"
    assert hpr["output_contract"]["version"] == "1.0.0"
    assert hpr["test_location"] == "tests/common/test_hpr.py"
    assert {"MA", "RPS", "PORTFOLIO_RISK"} <= set(operators)
    assert all(operators[name]["status"] == "candidate" for name in {"MA", "RPS", "PORTFOLIO_RISK"})


def test_risk_profile_is_registered_with_its_public_contract():
    registry = yaml.safe_load((INDICATORS / "registry.yaml").read_text(encoding="utf-8"))
    operators = {row["id"]: row for row in registry["operators"]}

    risk = operators["RISK_PROFILE"]
    assert risk["status"] == "stable"
    assert risk["module"] == "src.common.indicators.risk_profile"
    assert risk["public_api"] == ["calculate", "scan"]
    assert risk["algorithm_version"] == "1.3.0"
    assert risk["input_contract"]["version"] == "2.0.0"
    assert risk["output_contract"]["version"] == "2.0.0"
    assert risk["input_contract"]["fixed_parameters"]["hplr_horizon_trading_days"] == 40
    assert "holding_days" not in risk["input_contract"]["defaults"]
    assert risk["input_contract"]["defaults"]["lookback_years"] is None
    assert risk["output_contract"]["core_metrics"] == [
        {"id": "R01", "field": "max_drawdown", "dimension": "magnitude"},
        {"id": "R04", "field": "down_day_ratio", "dimension": "frequency"},
        {"id": "R03", "field": "longest_drawdown_duration_trading_days", "dimension": "duration"},
        {"id": "R05", "field": "rolling_holding_loss_ratio", "dimension": "loss_frequency"},
    ]
    assert risk["test_location"] == "tests/common/test_risk_profile.py"
    assert risk["cli_wrapper"] == ".agents/skills/etf-risk-profile/scripts/calculate.py"
