"""Offline-capable watchlist deployment tools. No launchd or product publication."""

import argparse
from contextlib import ExitStack, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
from uuid import uuid4

from src.common.batch_release import atomic_json, now
from src.common.watchlist_runtime import (
    CODE,
    MANIFEST,
    STATE_PATH,
    command,
    directory,
    validate_delivery,
)

EXPORT = (
    "src",
    "scripts",
    "config",
    "dashboards/update_catalog.py",
    ".agents/skills/etf-faf-classifier",
    "Makefile",
    "pyproject.toml",
    "uv.lock",
    "VERSION",
)
PYTHON = "3.13.5"


def sha(value):
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{40}", value):
        raise ValueError("supply a full commit SHA")
    return value


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory(code):
    files = {}
    for base in EXPORT:
        entry = code / base
        for path in [entry, *entry.rglob("*")]:
            if path.is_symlink() or path.name == ".env":
                raise ValueError(f"unsafe source: {path}")
            if not path.is_dir():
                files[str(path.relative_to(code))] = file_hash(path)
    return files


def environment(code):
    # Do not inherit an activated environment, credential variables or import paths.
    return {
        **{k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG") if k in os.environ},
        "AKSIGNAL_RELEASE": code.name,
    }


def probe(code, delivery, *, assets):
    args = ["--assets"] if assets else []
    process = subprocess.run(
        command(code, "scripts.maintenance.runtime_probe", *args),
        cwd=delivery,
        env=environment(code),
        check=True,
        capture_output=True,
        text=True,
        timeout=180,
    )
    if process.stderr:
        print(process.stderr, file=sys.stderr, end="")
    return json.loads(process.stdout)


def roots(runtime, delivery):
    directory(delivery)
    if not runtime.is_absolute() or runtime.resolve() != runtime:
        raise ValueError("runtime must be an absolute physical path")
    for root in (CODE, delivery):
        if runtime.is_relative_to(root) or root.is_relative_to(runtime):
            raise ValueError("runtime must be outside source and delivery")
    validate_delivery(delivery)


def export(code, commit):
    # Only tracked runtime files, never a copy of the working directory or its data.
    with subprocess.Popen(
        ["git", "archive", "--format=tar", commit, "--", *EXPORT], cwd=CODE, stdout=subprocess.PIPE
    ) as process:
        with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
            for item in archive:
                if not (item.isfile() or item.isdir()) or Path(item.name).name == ".env":
                    raise ValueError(f"invalid archive member: {item.name}")
                archive.extract(item, code, filter="data")
        if process.wait():
            raise ValueError("git archive failed")


def build(runtime, delivery, commit):
    roots(runtime, delivery)
    commit = sha(commit)
    if subprocess.check_output(["git", "cat-file", "-t", commit], cwd=CODE).strip() != b"commit":
        raise ValueError("expected a commit object")
    releases = runtime / "releases"
    releases.mkdir(parents=True, exist_ok=True)
    directory(releases)
    code = releases / commit
    code.mkdir()  # Never sync over an existing environment, even on retry.
    try:
        export(code, commit)
        sources = inventory(code)
        env = {**environment(code), "UV_PROJECT_ENVIRONMENT": str(code / ".venv")}
        for key in ("UV_CACHE_DIR", "UV_OFFLINE"):
            if key in os.environ:
                env[key] = os.environ[key]
        subprocess.run(
            ["uv", "sync", "--locked", "--only-group", "runtime", "--python", PYTHON],
            cwd=code,
            env=env,
            check=True,
        )
        subprocess.run(
            ["uv", "pip", "check", "--python", str(code / ".venv/bin/python")],
            cwd=code,
            env=env,
            check=True,
        )
        manifest = dict(
            schema=1,
            sha=commit,
            runtime=str(runtime),
            delivery=str(delivery),
            built_at=now(),
            sources=sources,
            lock_sha256=sources["uv.lock"],
        )
        atomic_json(code / MANIFEST, manifest)
        manifest["environment"] = probe(code, delivery, assets=False)
        atomic_json(code / MANIFEST, manifest)
    except BaseException:
        # Only the newly created, never activated directory.
        shutil.rmtree(code)
        raise
    return summary(code, manifest)


def summary(code, meta):
    return dict(
        sha=code.name,
        code=str(code),
        delivery=meta["delivery"],
        python=str(code / ".venv/bin/python"),
        built_at=meta["built_at"],
        manifest_sha256=file_hash(code / MANIFEST),
        lock_sha256=meta["lock_sha256"],
    )


def check(runtime, delivery, commit):
    roots(runtime, delivery)
    code = directory(runtime / "releases" / sha(commit))
    directory(code / ".venv")
    meta = json.loads((code / MANIFEST).read_text())
    if (
        meta["schema"] != 1
        or meta["sha"] != commit
        or meta["runtime"] != str(runtime)
        or meta["delivery"] != str(delivery)
        or meta["sources"] != inventory(code)
        or meta["lock_sha256"] != file_hash(code / "uv.lock")
    ):
        raise ValueError("release identity, paths or content changed")
    evidence = probe(code, delivery, assets=True)
    version = evidence.pop("asset_version", None)
    if not version or evidence != meta["environment"]:
        raise ValueError("missing asset or changed runtime environment")
    return {**summary(code, meta), "asset_version_at_check": version}


@contextmanager
def exclusive(path):
    # The scheduler and producer use these exact existing lock files.
    if path.is_symlink():
        raise ValueError(f"unsafe lock: {path}")
    with path.open("rb") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def status(runtime):
    directory(runtime)
    path = runtime / "current.json"
    if path.is_symlink():
        raise ValueError("invalid runtime pointer")
    if not path.exists():
        return {"sha": None}
    current = json.loads(path.read_text())
    sha(current["sha"])
    if not re.fullmatch("[0-9a-f]{32}", current["id"]):
        raise ValueError("invalid activation id")
    return current


def scheduler_spec(runtime):
    """Resolve one pinned launch without executing it or following a moving symlink."""
    current = status(runtime)
    if not current["sha"]:
        raise ValueError("no active release")
    code = directory(runtime / "releases" / current["sha"])
    delivery = directory(current["delivery"])
    validate_delivery(delivery)
    directory(code / ".venv")
    manifest = code / MANIFEST
    if file_hash(manifest) != current["manifest_sha256"]:
        raise ValueError("active manifest changed")
    meta = json.loads(manifest.read_text())
    if (
        meta["delivery"] != str(delivery)
        or meta["runtime"] != str(runtime)
        or meta["sha"] != code.name
        or meta["sources"] != inventory(code)
    ):
        raise ValueError("active deployment changed")
    return dict(
        args=command(code, "src.research.etf_watchlist_scheduler"),
        cwd=delivery,
        env=environment(code),
    )


def switch(runtime, delivery, commit=None, *, rollback=False):
    roots(runtime, delivery)
    directory(runtime)
    state = delivery / STATE_PATH
    with ExitStack() as stack:
        lockfile = runtime / "deploy.lock"
        if lockfile.is_symlink():
            raise ValueError("unsafe deployment lock")
        lockfile.touch(exist_ok=True)
        stack.enter_context(exclusive(lockfile))
        # Match scheduler -> producer order. No creation or writes in delivery.
        for lock in (state / "scheduler/run.lock", state / "run.lock"):
            stack.enter_context(exclusive(lock))
        old = status(runtime)
        if old["sha"] and old["delivery"] != str(delivery):
            raise ValueError("cannot change delivery during activation")
        if rollback:
            commit = old.get("previous")
            if not commit:
                raise ValueError("no previous release")
        if old["sha"] == sha(commit):
            raise ValueError("already active")
        candidate = check(runtime, delivery, commit)
        if rollback and candidate["manifest_sha256"] != old["previous_manifest_sha256"]:
            raise ValueError("previous deployment manifest changed")
        record = dict(
            **candidate,
            previous=old["sha"],
            previous_manifest_sha256=old.get("manifest_sha256"),
            activated_at=now(),
            operation="rollback" if rollback else "activate",
            id=uuid4().hex,
        )
        history = runtime / "history"
        history.mkdir(exist_ok=True)
        directory(history)
        if old["sha"]:
            atomic_json(history / f"{old['id']}.json", old)
        atomic_json(runtime / "current.json", record)
        return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "build", "check", "activate", "rollback"))
    parser.add_argument("--runtime", required=True)
    parser.add_argument("--delivery")
    parser.add_argument("--sha")
    args = parser.parse_args()
    runtime = Path(args.runtime)
    if args.action == "status":
        result = status(runtime)
        if result["sha"]:
            spec = scheduler_spec(runtime)
            result["scheduler_command"] = spec["args"]
    else:
        if not args.delivery:
            parser.error("--delivery required")
        delivery = Path(args.delivery)
        if args.action == "rollback":
            result = switch(runtime, delivery, rollback=True)
        else:
            fn = {"activate": switch, "build": build, "check": check}[args.action]
            result = fn(runtime, delivery, args.sha)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
            print(exc.stderr, file=sys.stderr)
        raise SystemExit(f"runtime: {exc}") from exc
