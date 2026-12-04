"""ETF watchlist adapters for the shared HPR financial operator."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path

import numpy as np

from src.common.indicators import hpr as hpr_operator
from src.market_facts.etf_adjusted import (
    read_adjusted_manifest,
    read_watchlist_adjusted_batch,
)

HPR_CALCULABLE = hpr_operator.CALCULABLE


def load_hpr(manifest_path, target, symbols, *, require_store=False):
    """Validate a watchlist price manifest and calculate HPR from adjusted closes."""
    if manifest_path is None:
        return {}, None

    manifest_path = Path(manifest_path).resolve()
    if not manifest_path.is_file():
        return {}, None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("dataset") == "etf_watchlist_adjusted_price":
        manifest, _ = read_watchlist_adjusted_batch(manifest_path, target, symbols)
        candidate_manifest = watchlist_hpr_manifest(manifest, target)
        output = hpr_operator.scan(
            candidate_manifest,
            base_dir=manifest_path.parent,
            as_of=target.isoformat(),
            lookback_years=2,
        )
        return validate_hpr_output(output, target, symbols), output
    if require_store or "pipeline_version" in manifest:
        manifest = read_adjusted_manifest(manifest_path, target, symbols)
        if not manifest["instruments"]:
            return {}, None
    if manifest.get("lookback_years", 2) != 2:
        raise ValueError("赔率 manifest 必须使用 2 年观察窗口")
    output = hpr_operator.scan(
        manifest,
        base_dir=manifest_path.parent,
        as_of=target.isoformat(),
        lookback_years=2,
    )
    if output["requested_as_of"] != target.isoformat() or output["lookback_years"] != 2:
        raise ValueError("赔率计算目标日或观察窗口不匹配")

    return validate_hpr_output(output, target, symbols), output


def watchlist_hpr_manifest(manifest, target):
    """Project one accepted adjusted-price manifest into the shared HPR input contract."""
    target_text = target.isoformat()
    return {
        "as_of": target_text,
        "completed_through": manifest["completed_through"],
        "lookback_years": manifest.get("lookback_years", 2),
        "instruments": [{
            "symbol": item["symbol"],
            "series_mode": "etf",
            "price_basis": "adjusted_etf_close",
            "adjustment_method": "qfq",
            "source": item["source"],
            "source_endpoint": item["source_endpoint"],
            "prices_csv": item["prices_csv"],
            "calendar_csv": manifest["calendar"]["csv"],
            "calendar_start": manifest["calendar"]["start"],
            "calendar_end": manifest["calendar"]["end"],
            "listing_date": item["listing_date"],
            "listing_date_verified": item["listing_date_verified"],
            "source_window_start": item["source_window_start"],
            "point_in_time_verified": False,
        } for item in manifest["instruments"]],
    }


def calculate_hpr_history(manifest_path, target, symbols, dates, current_records):
    """Recalculate rolling HPR for recent sessions from this release's adjusted asset."""
    manifest_path = Path(manifest_path).resolve()
    manifest, _ = read_watchlist_adjusted_batch(manifest_path, target, symbols)
    if len(dates) < 1 or dates[-1] != target.isoformat():
        raise ValueError("HPR trend dates must end at the published target date")
    if set(current_records) != set(symbols):
        raise ValueError("HPR trend requires the complete current-symbol result set")

    candidate_manifest = watchlist_hpr_manifest(manifest, target)
    records_by_date = {target.isoformat(): current_records}
    for day_text in dates[:-1]:
        output = hpr_operator.scan(
            candidate_manifest,
            base_dir=manifest_path.parent,
            as_of=day_text,
            lookback_years=manifest.get("lookback_years", 2),
        )
        records_by_date[day_text] = validate_hpr_output(
            output, date.fromisoformat(day_text), symbols,
        )

    rows = []
    for code in sorted(symbols):
        observations = []
        for day_text in dates:
            record = records_by_date[day_text][code]
            value = record.get("hpr")
            finite_value = (
                float(value) if value is not None and np.isfinite(float(value)) else None
            )
            observations.append({
                "date": day_text,
                "hpr": finite_value,
                "calculation_status": record["calculation_status"],
                "data_quality_status": record["data_quality_status"],
            })
        rows.append({"symbol": code, "observations": observations})
    return {
        "version": "1.0",
        "engine_version": hpr_operator.ENGINE_VERSION,
        "lookback_years": manifest.get("lookback_years", 2),
        "trade_date": target.isoformat(),
        "observation_dates": dates,
        "adjusted_manifest_sha256": manifest["manifest_sha256"],
        "results": rows,
    }


def validate_hpr_output(output, target, symbols):
    if output["requested_as_of"] != target.isoformat() or output["lookback_years"] != 2:
        raise ValueError("赔率计算目标日或观察窗口不匹配")
    records = {}
    for record in output["results"]:
        symbol = record["symbol"]
        if symbol not in symbols:
            raise ValueError(f"赔率 manifest 含观察样本之外的证券: {symbol}")
        if symbol in records:
            raise ValueError(f"赔率 manifest 含重复证券: {symbol}")
        if record["series_mode"] != "etf":
            raise ValueError(f"{symbol} 看板赔率必须使用 ETF 自身行情")
        if record["price_basis"] != "adjusted_etf_close":
            raise ValueError(f"{symbol} 赔率价格口径无效")
        if record["calculation_status"] in HPR_CALCULABLE:
            if record["as_of"] != target.isoformat():
                raise ValueError(f"{symbol} 赔率目标行情日不匹配")
            if record["calculation_status"] in {"OK", "AT_HIGH"} and record["hpr"] is None:
                raise ValueError(f"{symbol} 可计算赔率缺少数值")
        records[symbol] = record
    return records


def add_hpr_columns(result, records):
    """Attach HPR values and quality fields without raw-price fallback."""
    hpr_values = []
    calc_statuses = []
    quality_statuses = []
    explanations = []
    for code in result["代码"]:
        record = records.get(code)
        if record is None:
            hpr_values.append(np.nan)
            calc_statuses.append("UNAVAILABLE")
            quality_statuses.append("UNAVAILABLE")
            explanations.append("缺少复权 ETF 行情 manifest 或该证券价格序列")
            continue
        valid = record["calculation_status"] in HPR_CALCULABLE
        hpr_values.append(record["hpr"] if valid else np.nan)
        calc_statuses.append(record["calculation_status"])
        quality_statuses.append(record["data_quality_status"])
        explanations.append("；".join(record.get("warnings", [])))
    result["2年赔率"] = hpr_values
    result["赔率状态"] = calc_statuses
    result["赔率数据质量"] = quality_statuses
    result["赔率说明"] = explanations
    return result
