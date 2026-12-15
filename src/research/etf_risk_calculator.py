"""ETF-code input adapter for the shared ETF Risk Profile operator.

Reads verified series from the formally published asset or an explicitly
admitted isolated candidate, then forwards an explicitly declared input
projection to the shared Financial Operator. No price adjustment,
interpolation or basis fallback is performed here. R05 is fixed at HPLR-40D
(40 trading days).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from src.common.indicators import risk_profile as risk_operator
from src.market_facts.etf_adjusted import (
    check_coverage,
    read_watchlist_adjusted_batch,
    validate_asset_admission,
)

CALCULATOR_VERSION = "1.3.0"
DEFAULT_LOOKBACK_YEARS = 2
WATCHLIST_STATE = Path("data/sources/etf_adjusted/v1.1/watchlist_daily_750k")
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def normalize_etf_code(code):
    """Accept six-digit SH/SZ ETF codes, optionally with .SH or .SZ suffix."""
    if not isinstance(code, str):
        raise ValueError("invalid ETF code; expected a string")
    text = code.strip().upper()
    match = re.fullmatch(r"(\d{6})(?:\.(SH|SZ))?", text)
    if not match:
        raise ValueError(
            f"invalid ETF code {code!r}; expected six digits, optionally .SH or .SZ"
        )
    return match.group(1), match.group(2)


def _latest_version_dir(state: Path) -> Path:
    pointer = state / "latest"
    if not pointer.is_symlink():
        raise ValueError(
            f"published ETF adjusted asset latest pointer missing or not a symlink: {pointer}"
        )
    versions = (state / "versions").resolve()
    version_dir = pointer.resolve()
    if version_dir.parent != versions or not version_dir.is_dir():
        raise ValueError("ETF adjusted asset latest pointer escapes versions directory")
    return version_dir


def _resolve_asset_manifest(
    root, asset_manifest, *, preferred_code=None, require_full_history=False
):
    root_path = Path(root).resolve() if root is not None else PROJECT_ROOT
    if asset_manifest is not None:
        manifest_path = Path(asset_manifest).resolve()
        if not manifest_path.is_file():
            raise ValueError(f"asset manifest not found: {manifest_path}")
    else:
        state = root_path / WATCHLIST_STATE
        version_dir = _latest_version_dir(state)
        manifest_path = version_dir / "asset" / "manifest.json"
        if not manifest_path.is_file():
            raise ValueError(f"latest asset manifest missing: {manifest_path}")
        if preferred_code is not None:
            coverage = check_coverage(preferred_code, root=root_path)
            item = coverage["results"][0]
            source = item.get("source")
            if require_full_history and not item.get("covered"):
                detail = "; ".join(item.get("issues") or [])
                if item.get("gaps"):
                    detail = f"gaps={item['gaps']}"
                raise ValueError(
                    f"{preferred_code}: full-history coverage insufficient"
                    + (f" ({detail})" if detail else "")
                )
            if item.get("covered") and source:
                manifest_path = (root_path / source["manifest"]).resolve()
            elif source and source.get("published") is True:
                # If full listing history is unavailable, standard lookback
                # calculations continue to use only the trusted formal asset.
                manifest_path = (root_path / source["manifest"]).resolve()
    admission = validate_asset_admission(manifest_path, root=root_path)
    release = (
        admission["receipt_data"]
        if admission["kind"] == "published" else None
    )
    release_version = manifest_path.parent.parent.name if release else None

    preview = json.loads(manifest_path.read_text(encoding="utf-8"))
    target_text = preview.get("as_of") or preview.get("completed_through")
    if not isinstance(target_text, str):
        raise ValueError("asset manifest requires as_of/completed_through")
    asset_target = risk_operator.day(target_text)
    if release is not None and release.get("trade_date") != asset_target.isoformat():
        raise ValueError("latest release trade_date does not match asset manifest")
    return (
        root_path, manifest_path, release, release_version, asset_target, admission
    )


def _asset_provenance(
    manifest_path, manifest, asset_target, release, release_version, root, admission
):
    try:
        display_path = str(manifest_path.resolve().relative_to(root.resolve()))
    except ValueError:
        display_path = str(manifest_path.resolve())
    return {
        "calculator": "ETF Risk Calculator",
        "calculator_version": CALCULATOR_VERSION,
        "operator_version": risk_operator.ENGINE_VERSION,
        "profile_version": risk_operator.PROFILE_VERSION,
        "asset_manifest": display_path,
        "asset_manifest_sha256": manifest["manifest_sha256"],
        "asset_trade_date": asset_target.isoformat(),
        "asset_release_version": release_version,
        "asset_source_version": release.get("source_version") if release else None,
        "asset_release_status": release.get("status") if release else None,
        "asset_admission_kind": admission["kind"],
        "asset_admission_status": admission["status"],
        "asset_admission_receipt": admission["receipt"],
        "asset_admission_receipt_sha256": admission["receipt_sha256"],
    }


def _project_spec(item, manifest):
    calendar = manifest["calendar"]
    return {
        "symbol": item["symbol"],
        "series_mode": "etf",
        "price_basis": item["price_basis"],
        "adjustment_method": item["adjustment_method"],
        "source": item["source"],
        "source_endpoint": item["source_endpoint"],
        "prices_csv": item["prices_csv"],
        "calendar_csv": calendar["csv"],
        "calendar_start": calendar["start"],
        "calendar_end": calendar["end"],
        "listing_date": item.get("listing_date"),
        "listing_date_verified": item.get("listing_date_verified") is True,
        "source_window_start": item.get("source_window_start"),
        "history_start_reason": item.get("history_start_reason"),
        "point_in_time_verified": item.get("point_in_time_verified") is True,
    }


def calculate_etfs(
    codes=None,
    *,
    root=None,
    as_of=None,
    lookback_years=DEFAULT_LOOKBACK_YEARS,
    asset_manifest=None,
):
    """Return ETF Risk Profile results for requested codes or the whole asset."""
    suffix_by_code = {}
    if codes is not None:
        if isinstance(codes, (str, bytes)):
            raise ValueError("codes must be an iterable of ETF code strings")
        for code in codes:
            normalized, suffix = normalize_etf_code(code)
            if normalized in suffix_by_code and suffix_by_code[normalized] != suffix:
                raise ValueError(f"conflicting suffixes for ETF code {normalized}")
            suffix_by_code[normalized] = suffix
        if not suffix_by_code:
            raise ValueError("codes must be a nonempty iterable of ETF code strings")

    preferred_code = (
        next(iter(suffix_by_code)) if codes is not None and len(suffix_by_code) == 1
        else None
    )
    root_path, manifest_path, release, release_version, asset_target, admission = (
        _resolve_asset_manifest(
            root,
            asset_manifest,
            preferred_code=preferred_code,
            require_full_history=lookback_years is None,
        )
    )
    calc_target = asset_target
    if as_of is not None:
        calc_target = risk_operator.day(as_of)
        if calc_target > asset_target:
            raise ValueError(
                f"as_of {calc_target} exceeds latest asset completed_through {asset_target}"
            )

    manifest, _series = read_watchlist_adjusted_batch(
        manifest_path,
        asset_target,
        set(suffix_by_code) if codes is not None else None,
    )
    items_by_code = {item["symbol"]: item for item in manifest["instruments"]}
    if codes is not None:
        for code, suffix in suffix_by_code.items():
            item = items_by_code[code]
            if suffix and item.get("provider_symbol") != f"{code}.{suffix}":
                raise ValueError(
                    f"ETF code suffix mismatch: {code}.{suffix} vs provider symbol "
                    f"{item.get('provider_symbol')}"
                )

    operator_manifest = {
        "as_of": calc_target.isoformat(),
        "completed_through": manifest["completed_through"],
        "instruments": [
            _project_spec(item, manifest) for item in manifest["instruments"]
        ],
    }
    if lookback_years is not None:
        operator_manifest["lookback_years"] = lookback_years

    output = risk_operator.scan(
        operator_manifest,
        base_dir=manifest_path.parent,
        as_of=calc_target.isoformat(),
        lookback_years=lookback_years,
    )
    common = _asset_provenance(
        manifest_path, manifest, asset_target, release, release_version, root_path,
        admission,
    )
    results = []
    for result in output["results"]:
        item = items_by_code[result["symbol"]]
        result["asset_provenance"] = {
            **common,
            "source_series_checked": True,
            "etf_name": item.get("name"),
            "provider_symbol": item.get("provider_symbol"),
            "candidate_quality_status": item.get("quality_status"),
            "corporate_action_status": item.get("corporate_action_status"),
            "corporate_action_history_complete": item.get(
                "corporate_action_history_complete"
            ),
            "prices_sha256": item.get("prices_sha256"),
        }
        results.append(result)
    return results


def calculate_etf(
    code,
    *,
    root=None,
    as_of=None,
    lookback_years=DEFAULT_LOOKBACK_YEARS,
    asset_manifest=None,
):
    """Return ETF Risk Profile V1.3 metrics for one six-digit ETF code."""
    return calculate_etfs(
        [code],
        root=root,
        as_of=as_of,
        lookback_years=lookback_years,
        asset_manifest=asset_manifest,
    )[0]
