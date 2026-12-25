"""Check the platform version independently of operator and asset versions."""

from pathlib import Path
import re
import tomllib


ROOT = Path(__file__).resolve().parents[1]


def test_platform_version_agrees_with_project_and_lock():
    version = (ROOT / "VERSION").read_text().strip()
    assert re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", version)
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    packages = tomllib.loads((ROOT / "uv.lock").read_text())["package"]
    assert project["version"] == version
    assert [p["version"] for p in packages if p["name"] == project["name"]] == [version]
