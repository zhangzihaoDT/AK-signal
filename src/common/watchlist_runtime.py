"""Physical roots for one watchlist process. Development defaults stay local."""

from dataclasses import dataclass
from pathlib import Path
import hashlib
import json
import os
import re
import sys

CODE = Path(__file__).resolve().parents[2]
STATE_PATH = Path("data/sources/etf_adjusted/v1.1/watchlist_daily_750k")
MANIFEST = "deployment.json"


def directory(path):
    path = Path(path)
    if not path.is_absolute() or not path.is_dir() or path.resolve() != path:
        raise ValueError(f"expected an existing physical directory: {path}")
    return path


def validate_delivery(root):
    directory(root)
    for relative in ("data", "dashboards", STATE_PATH, STATE_PATH / "scheduler"):
        directory(root / relative)


@dataclass(frozen=True)
class Layout:
    code: Path
    delivery: Path
    runtime: Path | None = None

    @property
    def state(self):
        return self.delivery / STATE_PATH

    @property
    def identity(self):
        if not self.runtime:
            return {}
        return {
            "runtime_sha": self.code.name,
            "runtime_python": str(self.code / ".venv/bin/python"),
        }

    def check_active(self):
        # Called under the same scheduler/producer locks required by activation.
        if self.runtime:
            current = json.loads((self.runtime / "current.json").read_text())
            if (
                current["sha"] != self.code.name
                or current["delivery"] != str(self.delivery)
                or current["manifest_sha256"]
                != hashlib.sha256((self.code / MANIFEST).read_bytes()).hexdigest()
            ):
                raise ValueError("inactive runtime release")


def layout(code=CODE):
    manifest = code / MANIFEST
    if (
        not manifest.exists()
        and code.parent.name != "releases"
        and "AKSIGNAL_RELEASE" not in os.environ
    ):
        return Layout(code, code)
    meta = json.loads(manifest.read_text())
    runtime = directory(meta["runtime"])
    delivery = directory(meta["delivery"])
    if (
        meta["schema"] != 1
        or not re.fullmatch("[0-9a-f]{40}", code.name)
        or meta["sha"] != code.name
        or code != runtime / "releases" / code.name
        or os.environ.get("AKSIGNAL_RELEASE") != code.name
        or Path(sys.prefix) != code / ".venv"
        or not sys.flags.isolated
        or Path.cwd() != delivery
    ):
        raise ValueError("runtime root, interpreter or release mismatch")
    validate_delivery(delivery)
    return Layout(code, delivery, runtime)


def command(code, module, *args):
    # -I excludes cwd, user site and PYTHONPATH. Never resolve the venv python symlink.
    bootstrap = (
        "import runpy,sys,pathlib;sys.path.insert(0,str(pathlib.Path(sys.prefix).parent));"
        "runpy.run_module(sys.argv.pop(1),run_name='__main__',alter_sys=True)"
    )
    return [str(code / ".venv/bin/python"), "-I", "-B", "-c", bootstrap, module, *args]


PATHS = layout()
