"""Deployment mechanics only. No live sources, scheduler or production roots."""

from datetime import date
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from dashboards import update_catalog
from scripts.maintenance import runtime
from src.common import watchlist_runtime as paths
from src.research import etf_watchlist_scheduler as scheduler


A, B = "a" * 40, "b" * 40


@pytest.fixture
def sandbox(tmp_path):
    root = tmp_path / "runtime space"
    delivery = tmp_path / "delivery"
    state = delivery / paths.STATE_PATH
    root.mkdir()
    (delivery / "dashboards").mkdir(parents=True)
    (state / "scheduler").mkdir(parents=True)
    (state / "scheduler/run.lock").touch()
    (state / "run.lock").touch()
    (state / "versions/sample").mkdir(parents=True)
    (state / "latest").symlink_to("versions/sample")
    return root, delivery, state


@pytest.fixture
def releases(sandbox, monkeypatch):
    root, delivery, state = sandbox
    monkeypatch.setattr(runtime, "EXPORT", ("uv.lock", "config"))
    for commit in (A, B):
        code = root / "releases" / commit
        (code / ".venv").mkdir(parents=True)
        (code / "config").mkdir()
        (code / "config/calendar").write_text(commit)
        (code / "uv.lock").write_text(commit)
        (code / paths.MANIFEST).write_text(
            json.dumps(
                dict(
                    schema=1,
                    sha=commit,
                    built_at="fixture",
                    runtime=str(root),
                    delivery=str(delivery),
                    sources=runtime.inventory(code),
                    lock_sha256=runtime.file_hash(code / "uv.lock"),
                    environment={"python": "3.13.5"},
                )
            )
        )
    monkeypatch.setattr(
        runtime, "probe", lambda *a, **kw: {"asset_version": "sample", "python": "3.13.5"}
    )
    return sandbox


def test_switch_rollback_and_stale_execution(releases):
    root, delivery, state = releases
    first = runtime.switch(root, delivery, A)
    a = paths.Layout(root / "releases" / A, delivery, root)
    a.check_active()
    with pytest.raises(ValueError, match="no previous"):
        runtime.switch(root, delivery, rollback=True)
    spec = runtime.scheduler_spec(root)
    second = runtime.switch(root, delivery, B)
    assert spec["env"]["AKSIGNAL_RELEASE"] == A
    assert spec["cwd"] == delivery
    assert spec["args"][0] == first["python"]
    assert runtime.scheduler_spec(root)["args"][0] == second["python"]
    with pytest.raises(ValueError, match="inactive"):
        a.check_active()
    assert runtime.status(root) == second
    assert runtime.switch(root, delivery, rollback=True)["sha"] == A
    a.check_active()
    assert (state / "latest").readlink() == Path("versions/sample")
    assert json.loads((root / "history" / (first["id"] + ".json")).read_text()) == first
    assert not (state / "rollback.json").exists()


@pytest.mark.parametrize("lock", ["scheduler/run.lock", "run.lock", "deploy.lock"])
def test_busy_never_switches(releases, lock):
    root, delivery, state = releases
    first = runtime.switch(root, delivery, A)
    with runtime.exclusive((root if lock == "deploy.lock" else state) / lock):
        with pytest.raises(BlockingIOError):
            runtime.switch(root, delivery, B)
    assert runtime.status(root) == first


def test_changed_sources_and_environment_fail_closed(releases, monkeypatch):
    root, delivery, _ = releases
    old = runtime.switch(root, delivery, A)
    (root / "releases" / B / "config/calendar").write_text("changed")
    with pytest.raises(ValueError, match="content"):
        runtime.switch(root, delivery, B)
    monkeypatch.setattr(
        runtime, "probe", lambda *a, **kw: {"asset_version": "sample", "python": "3.12"}
    )
    with pytest.raises(ValueError, match="environment"):
        runtime.check(root, delivery, A)
    assert runtime.status(root) == old


def test_pointer_failure_leaves_previous_release(releases, monkeypatch):
    root, delivery, _ = releases
    first = runtime.switch(root, delivery, A)
    write = runtime.atomic_json

    def fail(path, payload):
        if path.name == "current.json":
            raise OSError("disk full")
        write(path, payload)

    monkeypatch.setattr(runtime, "atomic_json", fail)
    with pytest.raises(OSError, match="disk full"):
        runtime.switch(root, delivery, B)
    assert runtime.status(root) == first


def test_reject_missing_and_aliased_paths(sandbox):
    root, delivery, state = sandbox
    with pytest.raises(ValueError):
        runtime.roots(delivery / "nested", delivery)
    alias = root.parent / "alias"
    alias.symlink_to(delivery)
    with pytest.raises(ValueError):
        runtime.roots(root, alias)
    (state / "scheduler/run.lock").unlink()
    with pytest.raises(FileNotFoundError):
        runtime.switch(root, delivery, A)
    assert not (state / "scheduler/run.lock").exists()
    assert not (root / "current.json").exists()
    with pytest.raises(ValueError):
        runtime.check(root, delivery, "../bad")
    with pytest.raises(FileNotFoundError):
        paths.layout(root / "releases" / A)


def test_physical_interpreter_and_cwd(releases, monkeypatch):
    root, delivery, _ = releases
    code = root / "releases" / A
    monkeypatch.setattr(scheduler, "PATHS", paths.Layout(code, delivery, root))

    def capture(command, **kwargs):
        assert command[0] == str(code / ".venv/bin/python")
        assert command[1:3] == ["-I", "-B"]
        assert command[-5:] == [
            "src.research.etf_watchlist_daily",
            "--date",
            "2026-12-18",
            "--publish",
            "--scheduled",
        ]
        assert kwargs["cwd"] == delivery
        raise RuntimeError("captured without spawning")

    monkeypatch.setattr(scheduler, "subprocess", SimpleNamespace(Popen=capture, PIPE=-1))
    with pytest.raises(RuntimeError, match="captured"):
        scheduler.run_production(date(2026, 12, 18))


def test_registry_uses_versioned_config_and_shared_catalog(sandbox, monkeypatch):
    _, delivery, state = sandbox
    catalog = delivery / "dashboards/index.html"
    monkeypatch.setattr(update_catalog, "CATALOG", catalog)
    (delivery / "config").mkdir()
    (delivery / "config/research_products.yaml").write_text("invalid")
    report = delivery / "data/audits/etf_risk_calculator/etf_risk_calculator.html"
    report.parent.mkdir(parents=True)
    report.write_text("fixture")
    entries = update_catalog.refresh()
    assert len(entries) == 9
    assert "../data/audits/etf_risk_calculator/" in catalog.read_text()
    lock = catalog.parent / ".catalog.lock"
    inode = lock.stat().st_ino
    update_catalog.refresh()
    assert lock.stat().st_ino == inode
    assert (state / "latest").readlink() == Path("versions/sample")


def test_rollback_rechecks_manifest_and_assets(releases, monkeypatch):
    root, delivery, _ = releases
    runtime.switch(root, delivery, A)
    current = runtime.switch(root, delivery, B)
    manifest = root / "releases" / A / paths.MANIFEST
    original = manifest.read_bytes()
    manifest.write_bytes(original + b"\n")
    with pytest.raises(ValueError, match="previous deployment"):
        runtime.switch(root, delivery, rollback=True)
    manifest.write_bytes(original)
    monkeypatch.setattr(runtime, "probe", lambda *args, **kw: {"python": "3.13.5"})
    with pytest.raises(ValueError, match="missing asset"):
        runtime.switch(root, delivery, rollback=True)
    assert runtime.status(root) == current


def test_catalog_writers_share_lock(sandbox, monkeypatch):
    _, delivery, _ = sandbox
    catalog = delivery / "dashboards/index.html"
    monkeypatch.setattr(update_catalog, "CATALOG", catalog)

    def inspect_lock():
        with pytest.raises(BlockingIOError):
            with runtime.exclusive(catalog.parent / ".catalog.lock"):
                pytest.fail("catalog writer did not hold shared lock")
        raise RuntimeError("stop before render")

    monkeypatch.setattr(update_catalog, "catalog_entries", inspect_lock)
    with pytest.raises(RuntimeError, match="stop before render"):
        update_catalog.refresh()
    assert not catalog.exists()
