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
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME", tmp_path / "runtime space")
    monkeypatch.setattr(paths, "PRODUCTION", tmp_path / "fixed")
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
                    environment={"python": "3.13.5", "packages": []},
                )
            )
        )
    monkeypatch.setattr(
        runtime,
        "probe",
        lambda *a, **kw: {"asset_version": "sample", "python": "3.13.5", "packages": []},
    )
    return sandbox


def test_switch_rollback_and_stale_execution(releases, monkeypatch):
    root, delivery, state = releases
    first = runtime.switch(root, delivery, A)
    a = paths.Layout(root / "releases" / A, delivery, root)
    monkeypatch.setattr(paths, "sys", SimpleNamespace(prefix=str(a.code / ".venv")))
    monkeypatch.setattr(paths, "environment_identity", lambda: {"python": "3.13.5", "packages": []})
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


@pytest.mark.parametrize(
    "name", ["captures", "versions", "runs", "issues", "delivery", "scheduler/alerts"]
)
def test_state_redirect_rejected(sandbox, name):
    root, delivery, state = sandbox
    if name == "versions":
        (state / name).rename(root / "versions")
    (state / name).symlink_to(root)
    with pytest.raises(ValueError, match="unsafe"):
        paths.validate_delivery(delivery)


def test_redirected_version_is_not_publishable(sandbox, monkeypatch):
    root, delivery, state = sandbox
    candidate = state / "versions/redirect"
    candidate.symlink_to(root)
    monkeypatch.setattr(scheduler.daily, "PATHS", paths.Layout(root / A, delivery, root))
    with pytest.raises(ValueError, match="unsafe"):
        scheduler.daily.point_latest(state, candidate)
    assert (state / "latest").readlink() == Path("versions/sample")
    (state / "latest").unlink()
    (state / "latest").symlink_to("versions/redirect")
    with pytest.raises(ValueError, match="physical"):
        paths.validate_delivery(delivery)


def test_nested_checkpoint_and_lock_redirect(sandbox, monkeypatch):
    root, delivery, state = sandbox
    checkpoint = state / "captures/20261218/20261217"
    checkpoint.mkdir(parents=True)
    (checkpoint / "raw").symlink_to(root)
    with pytest.raises(ValueError, match="unsafe"):
        paths.check_capture(state, checkpoint)
    with pytest.raises(ValueError, match="unsafe"):
        paths.check_capture(state, checkpoint / "raw/sub")
    monkeypatch.setattr(update_catalog, "CATALOG", delivery / "dashboards/index.html")
    (delivery / "dashboards/.catalog.lock").symlink_to(root / "absent")
    with pytest.raises(ValueError, match="unsafe"):
        update_catalog.refresh()
    assert not (root / "absent").exists()


def test_ashare_dynamic_evidence(sandbox, monkeypatch):
    from src.research import product_registry as registry

    code, delivery, _ = sandbox
    product = next(
        p
        for p in registry.load_registry(check_paths=False)["products"]
        if p["freshness"]["data_probe"] == "ashare_sources_end"
    )
    monkeypatch.setattr(registry, "expected_session", lambda *a: date(2026, 12, 18))
    monkeypatch.setattr(registry, "resolve_artifact", lambda p, r: delivery / "report")
    for root, day in ((code, "2026-11-01"), (delivery, "2026-12-18")):
        manifest = root / "scripts/exploration/a_share_index_technical_analysis/sources.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"indices": {"a": {"end": day}}}))

    def view():
        return registry.evaluate_products(
            code, delivery_root=delivery, registry={"products": [product]}
        )[0]

    item = view()
    assert item["source_as_of"] == item["data_as_of"] == "2026-12-18"
    manifest.unlink()
    item = view()
    assert item["source_as_of"] is item["data_as_of"] is None


@pytest.mark.parametrize("version,packages", [("3.13.4", []), ("3.13.5", [["extra", "1"]])])
def test_drift_after_activation(releases, monkeypatch, version, packages):
    root, delivery, _ = releases
    runtime.switch(root, delivery, A)
    active = paths.Layout(root / "releases" / A, delivery, root)
    monkeypatch.setattr(paths, "sys", SimpleNamespace(prefix=str(active.code / ".venv")))
    monkeypatch.setattr(
        paths, "environment_identity", lambda: dict(python=version, packages=packages)
    )
    with pytest.raises(ValueError, match="environment"):
        active.check_active()


def test_calendar_boundary():
    from datetime import datetime
    from scripts.maintenance import runtime_probe as probe

    calendar = SimpleNamespace(start=date(2024, 1, 1), end=date(2026, 12, 31))
    with pytest.warns(UserWarning, match="XSHG"):
        probe.check_calendar(calendar, datetime.fromisoformat("2026-12-31T15:59:59+00:00"))
    with pytest.raises(ValueError, match="coverage"):
        probe.check_calendar(calendar, datetime.fromisoformat("2026-12-31T16:00:00+00:00"))


@pytest.mark.parametrize("fault", ["sha", "python", "missing", "exit", "ok"])
def test_managed_child_receipt(sandbox, monkeypatch, fault):
    import sys

    root, delivery, _ = sandbox
    active = paths.Layout(root / A, delivery, root)
    monkeypatch.setattr(scheduler, "PATHS", active)
    payload = dict(status="PUBLISHED", **active.identity)
    if fault == "missing":
        del payload["environment_sha256"]
    if fault in ("sha", "python"):
        payload["runtime_" + fault] = "other"
    cmd = [
        sys.executable,
        "-I",
        "-B",
        "-c",
        "import sys; print(sys.argv[1]); sys.exit(int(sys.argv[2]))",
        json.dumps(payload),
        str(int(fault == "exit")),
    ]
    monkeypatch.setattr(scheduler, "runtime_command", lambda *args: cmd)
    result = scheduler.run_production(date(2026, 12, 18))
    assert result["status"] == ("PUBLISHED" if fault == "ok" else "FAILED")


def test_catalog_receipt_under_lock(sandbox, monkeypatch):
    from src.research import etf_watchlist_delivery as delivery

    _, shared, state = sandbox
    version = state / "versions/sample"
    (version / "release.json").write_text('{"trade_date":"2026-12-18"}')
    monkeypatch.setattr(update_catalog, "CATALOG", shared / "dashboards/index.html")
    monkeypatch.setattr(update_catalog, "verify_locked", lambda v: {"catalog_sha256": "test"})
    write = delivery.atomic_json

    def assert_locked(path, record):
        with pytest.raises(BlockingIOError):
            with runtime.exclusive(shared / "dashboards/.catalog.lock"):
                pytest.fail("unlocked receipt")
        write(path, record)

    monkeypatch.setattr(delivery, "atomic_json", assert_locked)
    assert delivery.complete(state, version)["catalog_sha256"] == "test"


@pytest.mark.parametrize(
    "broken",
    [
        "manifest.json",
        "audit.json",
        "actions/indexes/sh1.json",
        "events.json",
        "watchlist_manifest.json",
        "metrics.csv",
        "faf.csv",
        "sessions.csv",
        "sina_daily.parquet",
    ],
)
def test_bad_anchor_blocks_activation_and_rollback(releases, monkeypatch, broken):
    from scripts.maintenance import runtime_probe as probe

    root, delivery, state = releases
    inputs = delivery / "data"

    def save(name, value):
        path = inputs / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(json.dumps(value))
        return runtime.file_hash(path)

    digest = save("actions/indexes/sh1.json", {})
    audit = save("audit.json", {"indexes": {"sh1": digest}})
    base = save("manifest.json", {"evidence_audit": {"file": "audit.json", "sha256": audit}})
    frozen = save(
        "watchlist_manifest.json",
        {
            "records": [{"code": "1", "provider_symbol": "sh1", "identity_status": "VERIFIED"}],
            "metrics_file": "sample.csv",
            "metrics_sha256": save("sample.csv", {}),
        },
    )
    save("archive_contract.json", {"watchlist_count": 1, "watchlist_manifest_sha256": frozen})
    monkeypatch.setattr(probe.archive, "EVENTS_SHA256", save("events.json", []))
    monkeypatch.setattr(probe.archive, "V01", inputs)
    monkeypatch.setattr(probe.archive, "V10", inputs)
    monkeypatch.setattr(probe.daily, "BASE_MANIFEST", inputs / "manifest.json")
    monkeypatch.setattr(probe.daily, "BASE_SHA256", base)
    monkeypatch.setattr(probe.daily, "BASE_AUDIT", inputs)
    monkeypatch.setattr(probe.daily, "WATCHLIST_ARCHIVE", inputs)
    monkeypatch.setattr(probe.daily, "cohort_codes", lambda: {"1"})
    monkeypatch.setattr(probe.report, "FAF_SNAPSHOT", inputs / "faf.csv")
    (inputs / "sessions.csv").write_text("trade_date\n2026-11-27\n")
    (inputs / "faf.csv").write_text("symbol,exchange,name_cn,metadata_source\n1,SH,x,y\n")
    fields = "代码 现价 2年赔率 MA1 MA30 MA50 MA200 MA250 偏离MA30 偏离MA50 偏离MA200 偏离MA250"
    probe.pd.DataFrame([{k: 1 for k in fields.split()}]).to_csv(inputs / "metrics.csv", index=False)
    fields = "date close fund_code price_provider price_endpoint series_price_basis"
    probe.pd.DataFrame([{k: 1 for k in fields.split()}]).to_parquet(inputs / "sina_daily.parquet")
    original = runtime.probe

    def checked(*args, **kwargs):
        probe.check_anchors()
        return original(*args, **kwargs)

    monkeypatch.setattr(runtime, "probe", checked)
    runtime.switch(root, delivery, A)
    current = runtime.switch(root, delivery, B)
    (inputs / broken).write_text("invalid")
    for options in (dict(commit=A), dict(rollback=True)):
        with pytest.raises(ValueError):
            runtime.switch(root, delivery, **options)
        assert runtime.status(root) == current
        assert (state / "latest").readlink() == Path("versions/sample")


@pytest.fixture
def bound(releases, monkeypatch):
    root, delivery, state = releases
    runtime.switch(root, delivery, A)
    local = paths.Layout(delivery, delivery)
    for module in (scheduler, scheduler.daily, scheduler.delivery):
        monkeypatch.setattr(module, "PATHS", local)
    monkeypatch.setattr(update_catalog, "CATALOG", delivery / "dashboards/index.html")
    monkeypatch.setenv("HOME", str(delivery))
    monkeypatch.setenv("AKSIGNAL_RELEASE", A)
    return releases


def snapshot(root):
    return {
        p.relative_to(root): p.readlink() if p.is_symlink() else p.read_bytes() if p.is_file() else None
        for p in root.rglob("*")
    }


def invocation(**options):
    return SimpleNamespace(**dict(dict(status=False, dry_run=False, publish=False, scheduled=False,
                                       publish_version=None, rollback=False, date=None, offline=True,
                                       replay=None, max_requests=0), **options))


def clock():
    from datetime import datetime

    return datetime(2026, 12, 18, 21, tzinfo=scheduler.daily.SHANGHAI)


@pytest.mark.parametrize("options", [
    {"publish": True}, {"publish": True, "scheduled": True},
    {"publish_version": "20261218-1234567890abcdef"}, {"rollback": True}, {},
])
def test_bound_unmanaged_refused_before_lock(bound, options):
    _, delivery, state = bound
    (state / "run.lock").unlink()
    before = snapshot(delivery)
    with pytest.raises(ValueError, match="managed watchlist"):
        scheduler.daily.execute(invocation(**options), clock(), state)
    assert snapshot(delivery) == before


def test_bound_secondary_writers_and_aliases(bound):
    root, delivery, state = bound
    version = state / "versions/sample"
    alias = root / "alias"
    alias.symlink_to(state)
    (state / "scheduler/run.lock").unlink()
    before = snapshot(delivery)
    for action in (
        lambda: scheduler.poll(clock(), state, lambda _: pytest.fail("unexpected task")),
        lambda: scheduler.daily.point_latest(state, version),
        lambda: scheduler.delivery.complete(state, version, True),
        lambda: paths.Layout(root, root).check_writer(alias),
        lambda: paths.Layout(root, delivery, root / "other").check_writer(state),
    ):
        with pytest.raises(ValueError, match="managed watchlist|unsafe"):
            action()
    assert snapshot(delivery) == before


def test_fixed_delivery_survives_missing_activation(bound, monkeypatch):
    root, delivery, state = bound
    monkeypatch.setattr(paths, "PRODUCTION", delivery)
    (root / "current.json").unlink()
    with pytest.raises(ValueError, match="managed watchlist"):
        paths.Layout(delivery, delivery).check_writer(state)


def test_read_only_modes_need_no_write_identity(bound, monkeypatch):
    _, delivery, state = bound
    monkeypatch.setattr(scheduler.daily, "validate_release", lambda _: {"trade_date": "2026-12-17"})
    before = snapshot(delivery)
    assert scheduler.daily.execute(invocation(status=True), clock(), state)["status"] == "STATUS"
    assert scheduler.daily.execute(invocation(dry_run=True), clock(), state)["dry_run"]
    assert snapshot(delivery) == before


def test_bound_active_version_switch_and_product_rollback(bound, monkeypatch):
    root, delivery, state = bound
    daily = scheduler.daily
    active = paths.Layout(root / "releases" / A, delivery, root)
    monkeypatch.setattr(paths, "sys", SimpleNamespace(prefix=str(active.code / ".venv")))
    monkeypatch.setattr(paths, "environment_identity", lambda: {"python": "3.13.5", "packages": []})
    monkeypatch.setattr(daily, "PATHS", active)
    monkeypatch.setattr(scheduler.delivery, "PATHS", active)
    previous, candidate = "20261217-" + "1" * 16, "20261218-" + "2" * 16
    (state / "latest").unlink()
    for name, parent, day in [(previous, None, "2026-12-17"), (candidate, previous, "2026-12-18")]:
        version = state / "versions" / name
        version.mkdir()
        (version / "release.json").write_text(json.dumps(dict(source_version=parent, trade_date=day)))
    (state / "latest").symlink_to("versions/" + previous)
    monkeypatch.setattr(daily, "validate_release", lambda p: json.loads((p / "release.json").read_text()))
    monkeypatch.setattr(daily, "verify_source_captures", lambda *a: None)
    monkeypatch.setattr(update_catalog, "verify_locked", lambda v: {"catalog_sha256": "fixture"})
    result = daily.execute(invocation(publish_version=candidate), clock(), state)
    assert result["status"] == "PUBLISHED"
    assert daily.release_path(state).name == candidate
    assert daily.execute(invocation(rollback=True), clock(), state)["status"] == "ROLLED_BACK"
    assert daily.release_path(state).name == previous
    runtime.switch(root, delivery, B)
    before = snapshot(delivery)
    with pytest.raises(ValueError, match="inactive runtime"):
        daily.execute(invocation(publish=True), clock(), state)
    assert snapshot(delivery) == before


def test_mixed_catalog_rejected_before_lock(bound):
    root, delivery, _ = bound
    other = root / paths.STATE_PATH
    version = other / "versions/sample"
    version.mkdir(parents=True)
    before = snapshot(delivery)
    with pytest.raises(ValueError, match="catalog roots differ"):
        scheduler.delivery.complete(other, version, True)
    assert snapshot(delivery) == before


@pytest.mark.parametrize("folder", ["runs", "scheduler"])
def test_local_dated_receipt_redirect_fails_before_lock(bound, folder):
    root, delivery, protected = bound
    local = root / "dev"
    day = "2026-12-18"
    (local / folder).mkdir(parents=True)
    (protected / folder / day).mkdir(parents=True)
    (local / folder / day).symlink_to(protected / folder / day)
    before = snapshot(delivery), snapshot(local)
    with pytest.raises(ValueError, match="unsafe"):
        if folder == "runs":
            scheduler.daily.execute(invocation(publish=True), clock(), local)
        else:
            scheduler.poll(clock(), local, lambda _: pytest.fail("unexpected launch"))
    assert (snapshot(delivery), snapshot(local)) == before


@pytest.mark.parametrize("mode", ["rollback", "publish_version", "replay"])
def test_receipt_date_changed_by_version_rejects_redirect(bound, monkeypatch, mode):
    root, delivery, protected = bound
    local = root / "dev"
    name = "20261217-" + "1" * 16
    (local / "versions" / name).mkdir(parents=True)
    (local / "versions/current").mkdir()
    (local / "latest").symlink_to("versions/current")
    (local / "runs").mkdir()
    (local / "runs/2026-12-17").symlink_to(protected)
    monkeypatch.setattr(scheduler.daily, "validate_release",
                        lambda _: {"source_version": name, "trade_date": "2026-12-17"})
    before = snapshot(delivery)
    args = invocation(**{mode: True if mode == "rollback" else name})
    result = scheduler.daily.execute(args, clock(), local)
    assert result["status"] == "FAILED" and "unsafe path" in result["error"]
    assert (local / "latest").readlink() == Path("versions/current")
    assert not (local / "rollback.json").exists()
    assert snapshot(delivery) == before


@pytest.mark.parametrize("case", ["date", "nested", "spot", "reuse"])
def test_local_checkpoint_redirect_before_collection(bound, monkeypatch, case):
    root, delivery, protected = bound
    local = root / "dev"
    capture = local / "captures/20261218/20261217"
    args = invocation(review_from=None)
    if case == "date":
        capture.parent.mkdir(parents=True)
        capture.symlink_to(protected)
    else:
        capture.mkdir(parents=True)
        if case == "nested":
            (capture / "raw").symlink_to(protected)
        else:
            (local / "captures/link").symlink_to(protected)
            setattr(args, "spot_capture" if case == "spot" else "reuse_capture", "captures/link")
    before = snapshot(delivery), snapshot(local)
    previous, target = date(2026, 12, 17), date(2026, 12, 18)
    manifest = {"instruments": [{"source_window_start": "2026-01-01"}]}
    monkeypatch.setattr(scheduler.daily, "read_parent", lambda _: (previous, manifest, {}, {}))
    calendar = SimpleNamespace(days=[previous, target], digest="test")
    with pytest.raises(ValueError, match="unsafe"):
        scheduler.daily.run_version(local, target, local, calendar, args, None)
    assert (snapshot(delivery), snapshot(local)) == before
