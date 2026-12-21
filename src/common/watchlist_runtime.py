"""Physical roots for one watchlist process. Development defaults stay local."""

from dataclasses import dataclass
from pathlib import Path
from importlib.metadata import distributions
import platform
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

    state = root / STATE_PATH
    for name in ("captures", "runs", "issues", "versions", "delivery", "scheduler/alerts"):
        physical(state / name)
    for lock in (
        state / "run.lock",
        state / "scheduler/run.lock",
        root / "dashboards/.catalog.lock",
    ):
        physical(lock)
    latest = state / "latest"
    if latest.exists() and not latest.is_symlink():
        raise ValueError("unsafe latest")
    if latest.is_symlink():
        target = latest.readlink()
        if target.parent != Path("versions") or target.name == "..":
            raise ValueError("unsafe latest")
        directory(state / target)


def physical(path):
    if path.resolve() != path or path.is_symlink():
        raise ValueError(f"unsafe path: {path}")


def check_capture(state, path):
    if not path.is_relative_to(state / "captures") or ".." in path.parts:
        raise ValueError("unsafe capture")
    physical(path)
    # Only the selected checkpoint is writable. Never traverse the historical store.
    if path.exists():
        for parent, dirs, files in path.walk(on_error=raise_error):
            for name in dirs + files:
                if (parent / name).is_symlink():
                    raise ValueError(f"unsafe checkpoint: {parent / name}")


def raise_error(error):
    raise error


def lock_file(path):
    physical(path)
    return open(path, "a", opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW))


def environment_identity():
    return dict(
        python=platform.python_version(),
        packages=sorted([d.name, d.version] for d in distributions()),
    )


def environment_digest(environment):
    value = [environment["python"], environment["packages"]]
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()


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
            "environment_sha256": environment_digest(environment_identity()),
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
            validate_delivery(self.delivery)
            expected = json.loads((self.code / MANIFEST).read_text())["environment"]
            actual = environment_identity()
            if (
                directory(self.code / ".venv") != Path(sys.prefix)
                or actual["python"] != "3.13.5"
                or environment_digest(actual) != environment_digest(expected)
            ):
                raise ValueError("runtime environment changed")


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
