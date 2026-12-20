"""Read-only Research Product Registry V1.0.

The YAML registry is the single source of stable product definitions. This
module validates it, resolves artifact locations, derives data dates from
declared evidence, and exposes read-only list/status/check commands.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from typing import Any, Callable, Mapping
from zoneinfo import ZoneInfo

import yaml

from src.common.trading_calendar import default_calendar

ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = Path("config/research_products.yaml")
SCHEMA_PATH = Path("config/research_products.schema.json")
OPERATORS_PATH = Path("src/common/indicators/registry.yaml")
SHANGHAI = ZoneInfo("Asia/Shanghai")

ARTIFACT_RESOLVERS = {"fixed", "dated_glob", "etf_release", "basket_pointer"}
UPDATE_POLICIES = {"scheduled_daily", "on_demand", "fixed_snapshot"}
FRESHNESS_MODES = {"rolling", "fixed", "manual_input"}
DEPENDENCY_KINDS = {"asset", "config", "runtime", "external"}
THUMBNAILS = {"holdings", "etf", "risk", "energy", "channel", "futures", "ashape", "basket"}

FRESH = "FRESH"
FIXED_SNAPSHOT = "FIXED_SNAPSHOT"
MANUAL_INPUT_PENDING = "MANUAL_INPUT_PENDING"
STALE_PRODUCT = "STALE_PRODUCT"
STALE_DATA_ASSET = "STALE_DATA_ASSET"
UNKNOWN = "UNKNOWN"

STATUS_DESCRIPTIONS = {
    FRESH: "产品数据日与最近完整交易日一致",
    FIXED_SNAPSHOT: "固定研究快照，不按交易日滚动",
    MANUAL_INPUT_PENDING: "人工输入仍停留在旧交易日，等待更新",
    STALE_PRODUCT: "上游数据已更新，但产品产物尚未重新生成",
    STALE_DATA_ASSET: "产品依赖的数据资产本身落后于最近完整交易日",
    UNKNOWN: "无法从声明的真实证据核验",
}


class RegistryError(ValueError):
    """The Registry definition or one of its resolved paths is invalid."""


class ArtifactError(ValueError):
    """An artifact locator exists but cannot be verified."""


def parse_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if re.fullmatch(r"\d{8}", text):
        text = f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    if len(text) < 10:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def format_date(value: Any) -> str:
    if not value:
        return "暂无数据日期"
    parsed = parse_date(value)
    return parsed.isoformat() if parsed is not None else "日期未知"


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _as_date(value: Any) -> date | None:
    return value if isinstance(value, date) and not isinstance(value, datetime) else parse_date(value)


def _sha(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _latest_matching(root: Path, pattern: str, *, files_only: bool = True) -> Path | None:
    matches = sorted(root.glob(pattern))
    if files_only:
        matches = [path for path in matches if path.is_file()]
    return matches[-1] if matches else None


def _artifact_error(product: Mapping[str, Any], message: str) -> ArtifactError:
    return ArtifactError(f"{product['id']}: {message}")


def resolve_artifact(product: Mapping[str, Any], root: Path) -> Path | None:
    """Resolve the declared artifact without using mtime or deriving a new date."""
    spec = product["artifact"]
    resolver = spec["resolver"]
    raw = spec["path"]
    declared = root / raw
    path = (root / raw).resolve()
    if resolver == "fixed":
        return path if path.is_file() else None
    if resolver == "dated_glob":
        matches = sorted(
            item for item in root.glob(raw) if item.is_file()
        )
        return matches[-1] if matches else None
    if resolver == "etf_release":
        if not declared.is_file():
            return None
        versions = (declared.parent.parent / "versions").resolve()
        if path.parent.parent != versions:
            raise _artifact_error(product, "ETF report is outside versions")
        receipt_path = path.with_name("release.json")
        if not receipt_path.is_file():
            raise _artifact_error(product, "ETF release receipt missing")
        receipt = _read_json(receipt_path)
        expected = (receipt.get("files") or {}).get(path.name)
        if (
            receipt.get("status") != "ACCEPTED"
            or not expected
            or _sha(path) != expected
            or path.parent.parent.name != "versions"
        ):
            raise _artifact_error(product, "invalid ETF release")
        trade_date = str(receipt.get("trade_date", ""))
        if f"<title>75万手 ETF 均线观察 · {trade_date}</title>" not in path.read_text(
            encoding="utf-8"
        ):
            raise _artifact_error(product, "ETF report date mismatch")
        return path
    if resolver == "basket_pointer":
        if not path.is_file():
            return None
        pointer = _read_json(path)
        folder = (root / str(pointer.get("directory", ""))).resolve()
        runs = (root / ".run_day/runs").resolve()
        try:
            folder.relative_to(runs)
        except ValueError as exc:
            raise _artifact_error(product, "Basket pointer leaves .run_day/runs") from exc
        report = folder / "basket_compare.html"
        manifest = folder / "comparison_manifest.json"
        if not report.is_file() or not manifest.is_file():
            return None
        if (
            _sha(report) != pointer.get("report_sha256")
            or _sha(manifest) != pointer.get("manifest_sha256")
        ):
            raise _artifact_error(product, "Basket pointer hash mismatch")
        return report
    raise _artifact_error(product, f"unsupported artifact resolver: {resolver}")


# ── Evidence probes. Each probe reads declared evidence; no mtime fallback. ──

def _probe_az_snapshot_trade_date(root: Path, artifact: Path) -> date | None:
    path = artifact.with_name("snapshot.json")
    return parse_date(_read_json(path).get("trade_date")) if path.is_file() else None


def _probe_etf_volume_release_trade_date(root: Path, artifact: Path) -> date | None:
    path = artifact.with_name("release.json")
    return parse_date(_read_json(path).get("trade_date")) if path.is_file() else None


def _probe_etf_watchlist_release_trade_date(root: Path, artifact: Path) -> date | None:
    path = root / "data/sources/etf_adjusted/v1.1/watchlist_daily_750k/latest/release.json"
    if not path.is_file():
        return None
    payload = _read_json(path)
    return parse_date(payload.get("trade_date")) if payload.get("status") == "ACCEPTED" else None


def _probe_etf_risk_page_data_date(root: Path, artifact: Path) -> date | None:
    text = artifact.read_text(encoding="utf-8", errors="ignore")[:200_000]
    found = re.search(r'<meta name="data-date" content="(\d{4}-\d{2}-\d{2})">', text)
    return parse_date(found.group(1)) if found else None


def _probe_new_energy_page_snapshot_date(root: Path, artifact: Path) -> date | None:
    text = artifact.read_text(encoding="utf-8", errors="ignore")[:200_000]
    found = re.search(r"(?:(?:主)?行情)?快照截至\s*(\d{4}-\d{2}-\d{2})", text)
    return parse_date(found.group(1)) if found else None


def _probe_ashare_sources_end(root: Path, artifact: Path) -> date | None:
    path = root / "scripts/exploration/a_share_index_technical_analysis/sources.json"
    if not path.is_file():
        return None
    manifest = _read_json(path)
    ends: list[Any] = [
        scope.get("end")
        for scope in (manifest.get("indices") or {}).values()
        if isinstance(scope, dict) and scope.get("end")
    ]
    ends.extend(
        scope.get("end")
        for scope in (manifest.get("etf_overlays") or {}).values()
        if isinstance(scope, dict) and scope.get("end")
    )
    if manifest.get("core_cards"):
        ends.append(manifest["core_cards"].get("trade_date"))
    dates = [parsed for value in ends if (parsed := parse_date(value)) is not None]
    return min(dates) if dates else None


def _probe_holdings_snapshot_end(root: Path, artifact: Path) -> date | None:
    path = artifact.with_name("snapshot.json")
    if not path.is_file():
        return None
    queries = _read_json(path).get("queries")
    if isinstance(queries, dict):
        queries = list(queries.values())
    if not isinstance(queries, list) or not queries:
        return None
    last_dates: list[date] = []
    for query in queries:
        rows = query.get("rows") if isinstance(query, dict) else None
        if not isinstance(rows, list) or not rows:
            return None
        dates = [parsed for row in rows if (parsed := parse_date(row.get("date"))) is not None]
        if not dates:
            return None
        last_dates.append(max(dates))
    return min(last_dates) if last_dates else None


def _probe_ic500_page_data_date(root: Path, artifact: Path) -> date | None:
    text = artifact.read_text(encoding="utf-8", errors="ignore")[:200_000]
    dates = [parsed for value in re.findall(r"数据截至\s*(\d{4}-\d{2}-\d{2})", text)
             if (parsed := parse_date(value)) is not None]
    return max(dates) if dates else None


def _probe_ashape_receipt_end(root: Path, artifact: Path) -> date | None:
    path = artifact.with_name("receipt.json")
    if not path.is_file():
        return None
    payload = _read_json(path)
    values = [
        scope.get("end")
        for scope in (payload.get("indices") or {}).values()
        if isinstance(scope, dict) and scope.get("end")
    ]
    dates = [parsed for value in values if (parsed := parse_date(value)) is not None]
    return min(dates) if dates else None


def _probe_basket_manifest_end(root: Path, artifact: Path) -> date | None:
    path = artifact.with_name("comparison_manifest.json")
    return parse_date(_read_json(path).get("end")) if path.is_file() else None


PROBES: dict[str, Callable[[Path, Path], date | None]] = {
    "az_snapshot_trade_date": _probe_az_snapshot_trade_date,
    "etf_volume_release_trade_date": _probe_etf_volume_release_trade_date,
    "etf_watchlist_release_trade_date": _probe_etf_watchlist_release_trade_date,
    "etf_risk_page_data_date": _probe_etf_risk_page_data_date,
    "new_energy_page_snapshot_date": _probe_new_energy_page_snapshot_date,
    "ashare_sources_end": _probe_ashare_sources_end,
    "holdings_snapshot_end": _probe_holdings_snapshot_end,
    "ic500_page_data_date": _probe_ic500_page_data_date,
    "ashape_receipt_end": _probe_ashape_receipt_end,
    "basket_manifest_end": _probe_basket_manifest_end,
}


def expected_session(root: Path, now: datetime | None = None) -> date | None:
    """Return the latest completed session from the bounded XSHG calendar."""
    at = now or datetime.now(SHANGHAI)
    if at.tzinfo is None:
        at = at.replace(tzinfo=SHANGHAI)
    try:
        value = default_calendar(root).complete_day(at.astimezone(SHANGHAI))
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    return parse_date(value)


def classify_freshness(
    mode: str,
    data_as_of: date | None,
    source_as_of: date | None,
    expected_as_of: date | None,
) -> tuple[str, str | None]:
    """Map evidence dates to one of the five documented freshness outcomes."""
    if mode == "fixed":
        return (FIXED_SNAPSHOT, None) if data_as_of is not None else (
            UNKNOWN, "data_date_unavailable"
        )
    if data_as_of is None:
        return UNKNOWN, "data_date_unavailable"
    if expected_as_of is None:
        return UNKNOWN, "calendar_unavailable"
    if mode == "manual_input":
        if data_as_of == expected_as_of:
            return FRESH, None
        if data_as_of < expected_as_of:
            return MANUAL_INPUT_PENDING, "manual_input_older_than_reference"
        return UNKNOWN, "data_date_ahead_of_reference"
    if mode == "rolling":
        if source_as_of is None:
            return UNKNOWN, "source_date_unavailable"
        if source_as_of < expected_as_of:
            return STALE_DATA_ASSET, "source_date_older_than_reference"
        if source_as_of > expected_as_of:
            return UNKNOWN, "source_date_ahead_of_reference"
        if data_as_of < source_as_of:
            return STALE_PRODUCT, "product_date_older_than_source"
        if data_as_of > source_as_of:
            return UNKNOWN, "product_date_ahead_of_source"
        return FRESH, None
    return UNKNOWN, f"unsupported_freshness_mode:{mode}"


# ── Validation ───────────────────────────────────────────────────────────────

def _check_fields(obj: Any, allowed: set[str], required: set[str], label: str, errors: list[str]) -> bool:
    if not isinstance(obj, dict):
        errors.append(f"{label}: expected object")
        return False
    extra = sorted(set(obj) - allowed)
    missing = sorted(required - set(obj))
    if extra:
        errors.append(f"{label}: unknown fields: {', '.join(extra)}")
    if missing:
        errors.append(f"{label}: missing fields: {', '.join(missing)}")
    return not extra and not missing


def _check_relative_path(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return "must be a non-empty string"
    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        return "must be a relative path inside the repository"
    return None


def _matches_path(root: Path, value: str) -> bool:
    path = root / value
    if any(character in value for character in "*?["):
        return any(root.glob(value))
    return path.exists()


def _operator_versions(root: Path) -> dict[str, str]:
    path = root / OPERATORS_PATH
    if not path.is_file():
        raise FileNotFoundError(path)
    payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    result = {}
    for operator in payload.get("operators", []):
        if operator.get("status") == "stable":
            result[str(operator.get("id"))] = str(operator.get("algorithm_version"))
    return result


def validate_registry(
    registry: Any,
    root: Path = ROOT,
    *,
    check_paths: bool = True,
) -> list[str]:
    """Return deterministic human-readable errors; an empty list means valid."""
    errors: list[str] = []
    if not isinstance(registry, dict):
        return ["registry: expected mapping"]
    if set(registry) != {"schema_version", "products"}:
        errors.append("registry: only schema_version and products are allowed")
    if registry.get("schema_version") != 1:
        errors.append("registry.schema_version: expected 1")
    products = registry.get("products")
    if not isinstance(products, list) or not products:
        return errors + ["registry.products: expected non-empty list"]
    seen: set[str] = set()
    operator_versions: dict[str, str] = {}
    if check_paths:
        try:
            operator_versions = _operator_versions(root)
        except (OSError, yaml.YAMLError) as exc:
            errors.append(f"operator registry unreadable: {exc}")
    for index, product in enumerate(products):
        label = f"products[{index}]"
        if not isinstance(product, dict):
            errors.append(f"{label}: expected object")
            continue
        pid = product.get("id")
        if isinstance(pid, str):
            label = f"products[{index}]({pid})"
            if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", pid):
                errors.append(f"{label}.id: invalid slug")
            if pid in seen:
                errors.append(f"{label}.id: duplicate id")
            seen.add(pid)
        else:
            errors.append(f"{label}.id: expected string")
        _check_fields(
            product,
            {"id", "name", "status", "purpose", "display", "artifact", "generation",
             "data_refresh", "product_build",
             "data_dependencies", "operator_dependencies", "update_policy", "freshness"},
            {"id", "name", "status", "purpose", "display", "artifact", "generation",
             "data_dependencies", "operator_dependencies", "update_policy", "freshness"},
            label, errors,
        )
        for field in ("name", "purpose"):
            if not isinstance(product.get(field), str) or not product[field].strip():
                errors.append(f"{label}.{field}: expected non-empty string")
        if product.get("status") != "active":
            errors.append(f"{label}.status: only active products belong in this registry")

        display = product.get("display")
        if _check_fields(
            display, {"kind", "subtitle", "description", "thumbnail", "badge", "badge_class"},
            {"kind", "subtitle", "description", "thumbnail"}, f"{label}.display", errors,
        ):
            for field in ("kind", "subtitle", "description"):
                if not isinstance(display.get(field), str) or not display[field].strip():
                    errors.append(f"{label}.display.{field}: expected non-empty string")
            if display.get("thumbnail") not in THUMBNAILS:
                errors.append(f"{label}.display.thumbnail: unsupported thumbnail")
            if (display.get("badge") is None) != (display.get("badge_class") is None):
                errors.append(f"{label}.display: badge and badge_class must be set together")

        artifact = product.get("artifact")
        if _check_fields(artifact, {"resolver", "path"}, {"resolver", "path"}, f"{label}.artifact", errors):
            if artifact.get("resolver") not in ARTIFACT_RESOLVERS:
                errors.append(f"{label}.artifact.resolver: unsupported resolver")
            path_error = _check_relative_path(artifact.get("path"))
            if path_error:
                errors.append(f"{label}.artifact.path: {path_error}")
            elif check_paths:
                raw_path = artifact["path"]
                if artifact.get("resolver") == "dated_glob":
                    matched = any(root.glob(raw_path))
                elif artifact.get("resolver") == "basket_pointer":
                    matched = (root / raw_path).is_file()
                else:
                    matched = (root / raw_path).is_file()
                if not matched:
                    errors.append(f"{label}.artifact.path: no matching artifact")

        generation = product.get("generation")
        if _check_fields(
            generation, {"entrypoint", "command", "standard", "limitation"},
            {"entrypoint", "command", "standard", "limitation"}, f"{label}.generation", errors,
        ):
            if not isinstance(generation.get("standard"), bool):
                errors.append(f"{label}.generation.standard: expected boolean")
            if generation.get("standard") is False and not generation.get("limitation"):
                errors.append(f"{label}.generation.limitation: required for non-standard entry")
            if generation.get("command") is None and not generation.get("limitation"):
                errors.append(f"{label}.generation.limitation: required when command is null")
            entrypoint = generation.get("entrypoint")
            if entrypoint is not None:
                path_error = _check_relative_path(entrypoint)
                if path_error:
                    errors.append(f"{label}.generation.entrypoint: {path_error}")
                elif check_paths and not (root / entrypoint).is_file():
                    errors.append(f"{label}.generation.entrypoint: path does not exist")

        for field in ("data_refresh", "product_build"):
            entry = product.get(field)
            if entry is None:
                continue
            entry_label = f"{label}.{field}"
            if not _check_fields(
                entry, {"entrypoint", "command", "note"},
                {"entrypoint", "command", "note"}, entry_label, errors,
            ):
                continue
            for name in ("entrypoint", "command"):
                if not isinstance(entry.get(name), str) or not entry[name].strip():
                    errors.append(f"{entry_label}.{name}: expected non-empty string")
            path_error = _check_relative_path(entry.get("entrypoint"))
            if path_error:
                errors.append(f"{entry_label}.entrypoint: {path_error}")
            elif check_paths and not (root / entry["entrypoint"]).is_file():
                errors.append(f"{entry_label}.entrypoint: path does not exist")

        dependencies = product.get("data_dependencies")
        if not isinstance(dependencies, list):
            errors.append(f"{label}.data_dependencies: expected list")
        else:
            dep_ids: set[str] = set()
            for dep_index, dep in enumerate(dependencies):
                dep_label = f"{label}.data_dependencies[{dep_index}]"
                if not _check_fields(
                    dep, {"id", "kind", "role", "path", "source"},
                    {"id", "kind", "role"}, dep_label, errors,
                ):
                    continue
                dep_id = dep.get("id")
                if not isinstance(dep_id, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", dep_id):
                    errors.append(f"{dep_label}.id: invalid slug")
                elif dep_id in dep_ids:
                    errors.append(f"{dep_label}.id: duplicate dependency id")
                else:
                    dep_ids.add(dep_id)
                kind = dep.get("kind")
                if kind not in DEPENDENCY_KINDS:
                    errors.append(f"{dep_label}.kind: unsupported kind")
                if not isinstance(dep.get("role"), str) or not dep["role"].strip():
                    errors.append(f"{dep_label}.role: expected non-empty string")
                dep_path = dep.get("path")
                if dep_path is not None:
                    path_error = _check_relative_path(dep_path)
                    if path_error:
                        errors.append(f"{dep_label}.path: {path_error}")
                    elif check_paths and not _matches_path(root, dep_path):
                        errors.append(f"{dep_label}.path: path does not match: {dep_path}")
                if kind in {"asset", "config"} and not dep_path:
                    errors.append(f"{dep_label}.path: required for {kind} dependency")
                source = dep.get("source")
                if source is not None and (not isinstance(source, str) or not source.strip()):
                    errors.append(f"{dep_label}.source: expected non-empty string")

        operators = product.get("operator_dependencies")
        if not isinstance(operators, list):
            errors.append(f"{label}.operator_dependencies: expected list")
        else:
            for op_index, operator in enumerate(operators):
                op_label = f"{label}.operator_dependencies[{op_index}]"
                if not _check_fields(operator, {"id", "version"}, {"id", "version"}, op_label, errors):
                    continue
                if not isinstance(operator.get("id"), str) or not isinstance(operator.get("version"), str):
                    errors.append(f"{op_label}: id and version must be strings")
                elif check_paths and operator_versions.get(operator["id"]) != operator["version"]:
                    errors.append(
                        f"{op_label}: {operator['id']}@{operator['version']} is not a stable operator "
                        "in src/common/indicators/registry.yaml"
                    )

        update = product.get("update_policy")
        if _check_fields(update, {"mode", "note"}, {"mode"}, f"{label}.update_policy", errors):
            if update.get("mode") not in UPDATE_POLICIES:
                errors.append(f"{label}.update_policy.mode: unsupported policy")

        freshness = product.get("freshness")
        if _check_fields(
            freshness, {"mode", "data_probe", "source_probe", "reference", "note"},
            {"mode", "data_probe", "source_probe", "reference", "note"}, f"{label}.freshness", errors,
        ):
            mode = freshness.get("mode")
            if mode not in FRESHNESS_MODES:
                errors.append(f"{label}.freshness.mode: unsupported mode")
            if freshness.get("data_probe") not in PROBES:
                errors.append(f"{label}.freshness.data_probe: unknown probe")
            if freshness.get("source_probe") is not None and freshness.get("source_probe") not in PROBES:
                errors.append(f"{label}.freshness.source_probe: unknown probe")
            if mode in {"rolling", "manual_input"} and freshness.get("reference") != "latest_complete_session":
                errors.append(f"{label}.freshness.reference: latest_complete_session required")
            if mode == "rolling" and not freshness.get("source_probe"):
                errors.append(f"{label}.freshness.source_probe: required for rolling")
            if mode == "fixed" and (
                freshness.get("source_probe") is not None or freshness.get("reference") is not None
            ):
                errors.append(f"{label}.freshness: fixed snapshot must not declare a rolling reference")
    return errors


def load_registry(root: Path = ROOT, *, check_paths: bool = True) -> dict[str, Any]:
    path = root / REGISTRY_PATH
    try:
        registry = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise RegistryError(f"cannot read registry {path}: {exc}") from exc
    errors = validate_registry(registry, root, check_paths=check_paths)
    if errors:
        raise RegistryError("\n".join(errors))
    return registry


# ── Evaluation ───────────────────────────────────────────────────────────────

def _probe_value(name: str, root: Path, artifact: Path) -> date | None:
    try:
        return PROBES[name](root, artifact)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None


def evaluate_products(
    root: Path = ROOT,
    *,
    delivery_root: Path | None = None,
    now: datetime | None = None,
    registry: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    data = registry if registry is not None else load_registry(root, check_paths=False)
    expected = expected_session(root, now)
    delivery = delivery_root or root
    views: list[dict[str, Any]] = []
    for product in data["products"]:
        item: dict[str, Any] = {
            "id": product["id"],
            "name": product["name"],
            "status": product["status"],
            "freshness_mode": product["freshness"]["mode"],
            "expected_as_of": None if product["freshness"]["mode"] == "fixed" else _iso(expected),
            "data_as_of": None,
            "source_as_of": None,
            "freshness_status": UNKNOWN,
            "reason": None,
            "artifact": None,
            "artifact_error": None,
        }
        try:
            report = resolve_artifact(product, delivery)
        except (ArtifactError, OSError, ValueError, KeyError, TypeError) as exc:
            item["artifact_error"] = str(exc)
            item["reason"] = "artifact_unverifiable"
            views.append(item)
            continue
        if report is None:
            item["reason"] = "artifact_missing"
            views.append(item)
            continue
        item["artifact"] = str(report.relative_to(delivery.resolve()))
        data_as_of = _probe_value(product["freshness"]["data_probe"], root, report)
        source_probe = product["freshness"].get("source_probe")
        source_root = root if source_probe == "ashare_sources_end" else delivery
        source_as_of = _probe_value(source_probe, source_root, report) if source_probe else None
        status, reason = classify_freshness(
            product["freshness"]["mode"], data_as_of, source_as_of, expected
        )
        item.update(
            data_as_of=_iso(data_as_of),
            source_as_of=_iso(source_as_of),
            freshness_status=status,
            reason=reason,
        )
        views.append(item)
    return views


# ── Catalog projection and CLI ───────────────────────────────────────────────

def _modified_label(path: Path | None) -> str | None:
    return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M") if path else None


def _modified_time(path: Path | None) -> float:
    return path.stat().st_mtime if path and path.is_file() else 0.0


def _date_sort_key(value: str | None) -> int:
    parsed = parse_date(value)
    return parsed.toordinal() if parsed else 0


def build_catalog_entries(
    root: Path = ROOT,
    *,
    delivery_root: Path | None = None,
    now: datetime | None = None,
    registry: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Project Registry definitions + evidence into the existing catalog shape."""
    data = registry if registry is not None else load_registry(root, check_paths=False)
    evaluated = evaluate_products(root, now=now, registry=data, delivery_root=delivery_root)
    views = {view["id"]: view for view in evaluated}
    entries: list[dict[str, Any]] = []
    for product in data["products"]:
        pid = product["id"]
        view = views[pid]
        display = product["display"]
        report = None
        if view["artifact"]:
            candidate = ((delivery_root or root) / view["artifact"]).resolve()
            report = candidate if candidate.is_file() else None
        badge = display.get("badge")
        if report is None and view.get("artifact_error"):
            status_label, status_class = "校验失败", "paused"
        elif report is None and badge:
            status_label, status_class = "待生成", "unavailable"
        elif report is None:
            status_label, status_class = None, None
        elif badge:
            status_label, status_class = badge, display.get("badge_class")
        else:
            status_label, status_class = None, None
        entries.append({
            "id": pid,
            "title": product["name"],
            "subtitle": display["subtitle"],
            "kind": display["kind"],
            "description": display["description"],
            "thumbnail": display["thumbnail"],
            "report": report,
            "data_date": view["data_as_of"],
            "updated": _modified_label(report),
            "updated_at": _modified_time(report),
            "status_label": status_label,
            "status_class": status_class,
            "command": product["generation"].get("command") or "见 README",
            "_freshness": view["freshness_status"],
        })
    entries.sort(
        key=lambda entry: (_date_sort_key(entry.get("data_date")), entry.get("updated_at", 0)),
        reverse=True,
    )
    return entries


def _print_list(products: list[dict[str, Any]], *, as_json: bool) -> None:
    rows = [
        {
            "id": product["id"],
            "name": product["name"],
            "status": product["status"],
            "purpose": product["purpose"],
            "artifact_locator": product["artifact"]["path"],
            "update_policy": product["update_policy"]["mode"],
            "freshness_mode": product["freshness"]["mode"],
            "standard_generation": product["generation"]["standard"],
            "limitation": product["generation"]["limitation"],
        }
        for product in products
    ]
    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    for row in rows:
        print(f"{row['id']}\t{row['status']}\t{row['name']}")
        print(f"  {row['purpose']}")
        print(f"  artifact: {row['artifact_locator']}")
        print(f"  update: {row['update_policy']}; freshness: {row['freshness_mode']}; "
              f"standard_generation: {str(row['standard_generation']).lower()}")
        if row["limitation"]:
            print(f"  limitation: {row['limitation']}")


def _print_status(views: list[dict[str, Any]], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(views, ensure_ascii=False, indent=2))
        return
    for view in views:
        expected = "—" if view["freshness_mode"] == "fixed" else (view["expected_as_of"] or "UNKNOWN")
        print(
            f"{view['id']}\t{view['freshness_status']}\t"
            f"data={view['data_as_of'] or 'UNKNOWN'}\t"
            f"source={view['source_as_of'] or '—'}\t"
            f"expected={expected}"
        )
        print(f"  {STATUS_DESCRIPTIONS[view['freshness_status']]}"
              + (f" ({view['reason']})" if view.get("reason") else ""))
        if view.get("artifact_error"):
            print(f"  artifact_error: {view['artifact_error']}")


def _cmd_check(root: Path, *, now: datetime | None, as_json: bool) -> int:
    try:
        raw = yaml.safe_load((root / REGISTRY_PATH).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        print(f"Registry check failed: {exc}", file=sys.stderr)
        return 1
    errors = validate_registry(raw, root, check_paths=True)
    if not errors:
        views = evaluate_products(root, now=now, registry=raw)
        errors = [
            f"{view['id']}: {view['freshness_status']} ({view['reason']})"
            for view in views
            if view["freshness_status"] == UNKNOWN
        ]
    result = {
        "ok": not errors,
        "errors": errors,
        "product_count": (
            len(raw.get("products", []))
            if isinstance(raw, dict) and isinstance(raw.get("products", []), list)
            else 0
        ),
    }
    if not errors and isinstance(raw, dict):
        result["status_counts"] = {
            status: sum(1 for view in views if view["freshness_status"] == status)
            for status in sorted({view["freshness_status"] for view in views})
        }
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif errors:
        print("Registry check failed:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
    else:
        counts = ", ".join(f"{status}={count}" for status, count in result["status_counts"].items())
        print(f"Registry check OK: {result['product_count']} products; {counts}")
    return 0 if not errors else 1


def _parse_now(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=SHANGHAI)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_list = sub.add_parser("list", help="list stable research product definitions")
    p_list.add_argument("--json", action="store_true")
    p_status = sub.add_parser("status", help="derive read-only freshness status from evidence")
    p_status.add_argument("ids", nargs="*")
    p_status.add_argument("--json", action="store_true")
    p_status.add_argument("--now", help="evaluation time (ISO 8601, Asia/Shanghai if naive)")
    p_check = sub.add_parser("check", help="validate Registry definitions and current evidence")
    p_check.add_argument("--json", action="store_true")
    p_check.add_argument("--now", help="evaluation time (ISO 8601, Asia/Shanghai if naive)")
    args = parser.parse_args(argv)
    try:
        registry = load_registry(ROOT, check_paths=False)
    except RegistryError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if args.command == "list":
        _print_list(registry["products"], as_json=args.json)
        return 0
    if args.command == "status":
        now = _parse_now(args.now)
        views = evaluate_products(ROOT, now=now, registry=registry)
        by_id = {view["id"]: view for view in views}
        if args.ids:
            missing = [pid for pid in args.ids if pid not in by_id]
            if missing:
                print("unknown product id(s): " + ", ".join(missing), file=sys.stderr)
                return 2
            views = [by_id[pid] for pid in args.ids]
        _print_status(views, as_json=args.json)
        return 0
    return _cmd_check(ROOT, now=_parse_now(args.now), as_json=args.json)


if __name__ == "__main__":
    raise SystemExit(main())
