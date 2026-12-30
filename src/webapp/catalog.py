"""Read-only service model for the AKsignal V2.1 local web app.

The Research Product Registry stays the single source of stable definitions.
This module composes those definitions with the existing derived freshness
views. Nothing is cached and nothing is written: every call re-reads the
registry and the current artifact pointers, so a published data asset becomes
visible on the next request without rebuilding a static index.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from src.research import product_registry
from src.research import etf_watchlist_progress
from src.research.product_registry import SHANGHAI

FRESHNESS_STATUSES = (
    "FRESH",
    "FIXED_SNAPSHOT",
    "MANUAL_INPUT_PENDING",
    "STALE_PRODUCT",
    "STALE_DATA_ASSET",
    "UNKNOWN",
)

SERVICE_NAME = "aksignal"
API_CONTRACT = "v1"


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def service_version(root: Path) -> str:
    try:
        return (root / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "unknown"


def _modified_at(root: Path, artifact: str | None) -> str | None:
    if not artifact:
        return None
    try:
        stamp = (root / artifact).stat().st_mtime
    except OSError:
        return None
    return datetime.fromtimestamp(stamp, SHANGHAI).isoformat(timespec="seconds")


def _display_key(item: dict[str, Any]) -> tuple[str, str, str]:
    return (
        item.get("data_as_of") or "",
        item.get("artifact_modified_at") or "",
        item["id"],
    )


def _counts(products: list[dict[str, Any]]) -> dict[str, int]:
    counts = {status.lower(): 0 for status in FRESHNESS_STATUSES}
    counts["total"] = len(products)
    for item in products:
        key = str(item.get("freshness_status", "UNKNOWN")).lower()
        counts[key] = counts.get(key, 0) + 1
    return counts


def build_snapshot(root: Path = product_registry.ROOT, *, now: datetime | None = None) -> dict[str, Any]:
    """Evaluate the registry for one request, without caching or side effects."""
    root = Path(root)
    at = now.astimezone(SHANGHAI) if now is not None else datetime.now(SHANGHAI)
    registry = product_registry.load_registry(root, check_paths=False)
    views = product_registry.evaluate_products(root, now=at, registry=registry)
    by_id = {view["id"]: view for view in views}
    try:
        watchlist_progress = etf_watchlist_progress.project(root, at)
    except (OSError, ValueError, KeyError, TypeError):
        watchlist_progress = None
    products: list[dict[str, Any]] = []
    for definition in registry["products"]:
        view = by_id[definition["id"]]
        display = definition["display"]
        artifact = view.get("artifact")
        item = {
            "id": definition["id"],
            "name": definition["name"],
            "status": definition["status"],
            "purpose": definition["purpose"],
            "kind": display["kind"],
            "subtitle": display["subtitle"],
            "description": display["description"],
            "update_policy": definition["update_policy"]["mode"],
            "standard_generation": bool(definition["generation"]["standard"]),
            "limitation": definition["generation"].get("limitation"),
            "freshness_mode": view["freshness_mode"],
            "freshness_status": view["freshness_status"],
            "expected_as_of": view["expected_as_of"],
            "data_as_of": view["data_as_of"],
            "source_as_of": view["source_as_of"],
            "reason": view["reason"],
            "artifact": artifact,
            "artifact_url": f"/products/{definition['id']}/" if artifact else None,
            "artifact_error": view["artifact_error"],
            "artifact_modified_at": _modified_at(root, artifact),
        }
        if definition["id"] == etf_watchlist_progress.PRODUCT_ID and watchlist_progress:
            item["watchlist_progress"] = watchlist_progress
            item["progress_label"] = etf_watchlist_progress.label(watchlist_progress)
        if definition["id"] == etf_watchlist_progress.PRODUCT_ID:
            item["anchor_close_available"] = (
                root / etf_watchlist_progress.ANCHOR_SHADOW_HTML
            ).is_file()
            if item["anchor_close_available"]:
                item["anchor_close_url"] = f"/products/{definition['id']}/anchor-close/"
        products.append(item)
    products.sort(key=_display_key, reverse=True)
    return {
        "service": SERVICE_NAME,
        "version": service_version(root),
        "api_contract": API_CONTRACT,
        "generated_at": at.isoformat(timespec="seconds"),
        "expected_as_of": _iso(product_registry.expected_session(root, at)),
        "counts": _counts(products),
        "products": products,
    }


def build_product_detail(
    root: Path, product_id: str, *, now: datetime | None = None
) -> dict[str, Any] | None:
    """Return one product's evaluated view plus its stable registry definition."""
    snapshot = build_snapshot(root, now=now)
    match = next((item for item in snapshot["products"] if item["id"] == product_id), None)
    if match is None:
        return None
    registry = product_registry.load_registry(root, check_paths=False)
    definition = next(item for item in registry["products"] if item["id"] == product_id)
    detail = dict(match)
    detail.update({
        "display": definition["display"],
        "generation": definition["generation"],
        "update_policy_note": definition["update_policy"].get("note"),
        "data_dependencies": definition["data_dependencies"],
        "operator_dependencies": definition["operator_dependencies"],
        "freshness": definition["freshness"],
        "api_url": f"/api/products/{product_id}",
        "report_url": f"/products/{product_id}/",
    })
    return detail
