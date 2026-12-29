"""Register the AKsignal V2.1 local web app with svc (launchd agent).

svc owns the lifecycle: this script only writes the launchd plist and the
[services.aksignal] manifest block. Start/stop/enable/disable stay with svc.

    .venv/bin/python scripts/maintenance/aksignal_web_service.py --apply
    svc enable aksignal

Without --apply the script prints what it would write.
"""
from __future__ import annotations

import argparse
import os
import plistlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVICE_NAME = "aksignal"
LABEL = "local.aksignal.web"
HOST = "127.0.0.1"
PORT = 8765
SVC_CONFIG = Path(os.environ.get("SVC_CONFIG", "~/.config/svc/services.toml")).expanduser()
LAUNCH_AGENTS = Path("~/Library/LaunchAgents").expanduser()
PLIST_PATH = LAUNCH_AGENTS / f"{LABEL}.plist"
LOG_PATH = Path("~/Library/Logs/svc/aksignal-web.log").expanduser()


def service_block() -> str:
    return (
        "\n[services.aksignal]\n"
        'kind   = "agent"\n'
        f'label  = "{LABEL}"\n'
        'plist  = "~/Library/LaunchAgents/local.aksignal.web.plist"\n'
        f"port   = {PORT}\n"
        'health = "/api/health"\n'
        'groups = ["work"]\n'
        'expect = "running"\n'
    )


def build_plist(root: Path = ROOT) -> dict:
    # launchd resolves a symlinked interpreter to the base Python and loses the
    # venv; the runner script execs the venv interpreter so sys.prefix stays right.
    runner = root / "scripts/maintenance/aksignal_web_runner.sh"
    return {
        "Label": LABEL,
        "ProgramArguments": [
            "/bin/bash", str(runner),
        ],
        "WorkingDirectory": str(root),
        "EnvironmentVariables": {
            "PYTHONUNBUFFERED": "1",
            "PYTHONPATH": str(root),
            "PATH": "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        },
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "StandardOutPath": str(LOG_PATH),
        "StandardErrorPath": str(LOG_PATH),
    }


def add_service_block(text: str) -> str:
    if f"[services.{SERVICE_NAME}]" in text:
        return text
    base = text.rstrip("\n")
    return (base + "\n" if base else "") + service_block()


def remove_service_block(text: str) -> str:
    lines = text.splitlines(keepends=True)
    start = next(
        (i for i, line in enumerate(lines) if line.strip() == f"[services.{SERVICE_NAME}]"),
        None,
    )
    if start is None:
        return text
    end = len(lines)
    for i in range(start + 1, len(lines)):
        stripped = lines[i].strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            end = i
            break
    result = "".join(lines[:start] + lines[end:]).rstrip("\n")
    return result + "\n" if result else ""


def install(*, apply: bool = False, root: Path = ROOT) -> int:
    python = root / ".venv/bin/python"
    if not python.is_file():
        print(f"missing interpreter: {python}", file=sys.stderr)
        return 1
    if not SVC_CONFIG.is_file():
        print(f"svc manifest not found: {SVC_CONFIG}", file=sys.stderr)
        return 1
    text = SVC_CONFIG.read_text(encoding="utf-8")
    updated = add_service_block(text)
    plist_bytes = plistlib.dumps(build_plist(root), fmt=plistlib.FMT_XML, sort_keys=True)
    print(f"plist: {PLIST_PATH}")
    print(f"svc manifest: {SVC_CONFIG} [{'added' if updated != text else 'present'}]")
    if not apply:
        print("dry run: pass --apply to write")
        return 0
    LAUNCH_AGENTS.mkdir(parents=True, exist_ok=True)
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = PLIST_PATH.with_suffix(".plist.tmp")
    temporary.write_bytes(plist_bytes)
    os.replace(temporary, PLIST_PATH)
    if updated != text:
        config_tmp = SVC_CONFIG.with_suffix(".toml.aksignal.tmp")
        config_tmp.write_text(updated, encoding="utf-8")
        os.replace(config_tmp, SVC_CONFIG)
    print("installed; next: svc enable aksignal")
    return 0


def remove(*, apply: bool = False) -> int:
    text = SVC_CONFIG.read_text(encoding="utf-8") if SVC_CONFIG.is_file() else ""
    updated = remove_service_block(text)
    print(f"plist to remove: {PLIST_PATH}")
    print(f"svc block present: {updated != text}")
    if not apply:
        print("dry run: pass --apply to write")
        return 0
    if updated != text:
        SVC_CONFIG.write_text(updated, encoding="utf-8")
    PLIST_PATH.unlink(missing_ok=True)
    print("removed; if launchd still knows it, run: svc disable aksignal")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=("install", "remove"), nargs="?", default="install")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    return install(apply=args.apply) if args.action == "install" else remove(apply=args.apply)


if __name__ == "__main__":
    raise SystemExit(main())
