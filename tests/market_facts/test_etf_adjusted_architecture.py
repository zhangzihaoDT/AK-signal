import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
PACKAGE = SRC / "market_facts" / "etf_adjusted"

FORBIDDEN_PACKAGE_IMPORTS = (
    "scripts",
    "src.research",
    "src.observation",
    "src.etf_signal",
    "src.common.indicators",
    ".agents",
    "dashboards",
    "tests",
)

# Existing non-validation dependencies outside this migration's scope. Registered
# explicitly instead of silently expanding or hiding the architecture gate.
KNOWN_NON_VALIDATION_SCRIPT_DEPENDENCIES = {
    ("src/research/etf_watchlist_daily.py", "scripts.exploration"),
}
KNOWN_OUT_OF_SCOPE_MARKET_FACT_RESEARCH_DEPENDENCIES = {
    ("src/market_facts/stock_universe.py", "src.research.baskets"),
    ("src/market_facts/group_activity.py", "src.research.baskets"),
}


def _imported_modules(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
    return modules


def test_src_has_no_reverse_dependency_on_scripts_validation():
    violations = []
    for path in sorted(SRC.rglob("*.py")):
        for module in _imported_modules(path):
            if module == "scripts.validation" or module.startswith("scripts.validation."):
                violations.append(f"{path.relative_to(ROOT)}: {module}")
            if module == "scripts":
                text = path.read_text(encoding="utf-8")
                if re.search(r"from\s+scripts\s+import\s+validation\b", text):
                    violations.append(f"{path.relative_to(ROOT)}: scripts.validation")
    assert violations == []


def test_src_non_validation_script_dependencies_are_explicitly_registered():
    observed = set()
    for path in sorted(SRC.rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        for module in _imported_modules(path):
            if module == "scripts" or module.startswith("scripts."):
                if module == "scripts.validation" or module.startswith("scripts.validation."):
                    continue
                if module == "scripts":
                    prefix = "scripts"
                else:
                    prefix = ".".join(module.split(".")[:2])
                observed.add((relative, prefix))
        # Dynamic imports such as ``from scripts.exploration import ...``.
        for match in re.finditer(
            r"^\s*(?:from|import)\s+(scripts(?:\.[A-Za-z_][A-Za-z0-9_]*){0,1})",
            path.read_text(encoding="utf-8"),
            re.MULTILINE,
        ):
            module = match.group(1)
            if module == "scripts.validation" or module.startswith("scripts.validation."):
                continue
            observed.add((relative, module))
    assert observed == KNOWN_NON_VALIDATION_SCRIPT_DEPENDENCIES


def test_etf_adjusted_package_isolated_from_research_scripts_and_indicators():
    violations = []
    for path in sorted(PACKAGE.rglob("*.py")):
        for module in _imported_modules(path):
            if any(module == prefix or module.startswith(prefix + ".")
                   for prefix in FORBIDDEN_PACKAGE_IMPORTS):
                violations.append(f"{path.relative_to(ROOT)}: {module}")
    assert violations == []


def test_existing_out_of_scope_market_fact_research_dependencies_are_registered():
    observed = set()
    for path in sorted((SRC / "market_facts").glob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        for module in _imported_modules(path):
            if module == "src.research" or module.startswith("src.research."):
                observed.add((relative, "src.research.baskets"))
    assert observed == KNOWN_OUT_OF_SCOPE_MARKET_FACT_RESEARCH_DEPENDENCIES


def test_publishing_ownership_metadata_is_explicit():
    from src.market_facts.etf_adjusted import publishing

    assert publishing.DATA_ASSET_OWNER == "src.market_facts.etf_adjusted"
    assert "Product Publishing" in publishing.__doc__ or "Product Publishing" in (
        Path(publishing.__file__).read_text(encoding="utf-8")
    )
    assert publishing.TRANSITIONAL_WATCHLIST_PUBLISHER == "src.research.etf_watchlist_daily"


def test_etf_adjusted_is_a_single_package_not_a_parallel_module():
    assert not (SRC / "market_facts" / "etf_adjusted.py").exists()
    assert (PACKAGE / "__init__.py").is_file()
    assert not (SRC / "research" / "etf_full_history").exists()
    init_source = (PACKAGE / "__init__.py").read_text(encoding="utf-8")
    for name in (
        "read_watchlist_adjusted_batch",
        "read_watchlist_adjusted_manifest",
        "read_adjusted_manifest",
        "read_adjusted_closes",
        "check_coverage",
        "ensure_coverage",
        "run_backfill",
        "validate_asset_admission",
    ):
        assert name in init_source


def test_adjustment_engine_script_is_a_facade_not_a_second_core():
    path = ROOT / "scripts/validation/etf_adjustment_engine.py"
    source = path.read_text(encoding="utf-8")
    assert "src.market_facts.etf_adjusted.adjustment import" in source
    for name in ("def active_actions", "def adjust(", "def adjust_affine",
                 "def decimal_value", "def additive_cash", "def compare"):
        assert name not in source
