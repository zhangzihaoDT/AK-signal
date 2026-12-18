"""Architecture gate for the retired Market Facts daily pipeline."""
from __future__ import annotations

import ast
import re
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]

RETIRED_MODULES = {
    "src.observation",
    "src.daily_run",
    "src.daily_scheduler",
    "src.daily_schedule",
    "src.daily_hub",
    "src.hub.daily",
    "src.market_snapshot",
    "src.common.sleep_guard",
    "src.common.warnings",
}


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def test_retired_daily_modules_are_absent_and_not_imported():
    for module in sorted(RETIRED_MODULES):
        path = ROOT / (module.replace(".", "/") + ".py")
        assert not path.exists(), f"retired module still present: {module}"
        package = ROOT / module.replace(".", "/")
        assert not any(package.rglob("*.py")), f"retired package source still present: {module}"
    for scope in ("src", "scripts", "dashboards"):
        for path in sorted((ROOT / scope).rglob("*.py")):
            for module in _imports(path):
                assert not any(
                    module == retired or module.startswith(retired + ".")
                    for retired in RETIRED_MODULES
                ), f"{path.relative_to(ROOT)} imports retired module {module}"


def test_daily_make_targets_are_retired():
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    targets = set(re.findall(r"^([A-Za-z0-9_.-]+):", makefile, re.MULTILINE))
    assert not any(target.startswith("daily-scheduler-") for target in targets)
    for retired in ("run-day", "run-day-offline", "run-day-check", "run-day-status",
                    "run-day-summary", "stock-metrics", "stock-metrics-online"):
        assert retired not in targets


def test_ashare_cycle_has_no_daily_output_dependency():
    root = ROOT / "scripts/exploration/a_share_index_technical_analysis"
    for name in ("generate.py", "updater.py"):
        source = (root / name).read_text(encoding="utf-8")
        assert "outputs/observation" not in source
    assert "\"outputs\"" not in (root / "generate.py").read_text(encoding="utf-8")


def test_dashboard_catalog_is_nine_products_without_daily():
    html = (ROOT / "dashboards/index.html").read_text(encoding="utf-8")
    assert html.count('<article class="dashboard-card"') == 9
    assert 'id="market-facts-daily"' not in html
    assert "../outputs/observation/" not in html


def test_top_level_daily_commands_fail_closed():
    for command in ("run-day", "observation", "final-check", "run-summary"):
        completed = subprocess.run(
            [sys.executable, str(ROOT / "src/main.py"), command],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert completed.returncode == 2
        assert "已退役" in completed.stderr
