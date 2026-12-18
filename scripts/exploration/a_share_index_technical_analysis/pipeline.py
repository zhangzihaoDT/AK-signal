"""Independent ashare-cycle data refresh and offline product build."""
from __future__ import annotations

import argparse
import csv
from datetime import date, datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zoneinfo import ZoneInfo

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.common.batch_release import atomic_json  # noqa: E402

TOPIC_DIR = Path(__file__).resolve().parent
MANIFEST_REL = Path("scripts/exploration/a_share_index_technical_analysis/sources.json")
GENERATOR_REL = Path("scripts/exploration/a_share_index_technical_analysis/generate.py")
OUTPUT_DIR_REL = Path("data/audits/a_share_index_technical_analysis")
HTML_NAME = "csi500_price_channel.html"
REFRESH_RECEIPT_REL = OUTPUT_DIR_REL / "ashare_cycle_data_refresh_receipt.json"
BUILD_RECEIPT_REL = OUTPUT_DIR_REL / "ashare_cycle_product_build_receipt.json"
PRODUCT_ID = "csi500-price-channel"
SHANGHAI = ZoneInfo("Asia/Shanghai")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_bytes(data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def _normalize_now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(SHANGHAI)
    if now.tzinfo is None:
        return now.replace(tzinfo=SHANGHAI)
    return now.astimezone(SHANGHAI)


def _target_from_manifest(manifest: dict, expected_end: date | None = None) -> date:
    ends = {scope.get("end") for scope in manifest.get("indices", {}).values()}
    if len(ends) != 1 or None in ends:
        raise ValueError("ashare-cycle indices do not share one end date")
    target = date.fromisoformat(next(iter(ends)))
    if expected_end is not None and target != expected_end:
        raise ValueError("manifest end differs from the expected refresh target")
    return target


def _check_index_series(root: Path, code: str, scope: dict, target: date) -> dict:
    source = root / scope["source"]
    audit_path = root / scope["source_audit"]
    if _sha(source) != scope["source_sha256"]:
        raise ValueError(f"{code}: source hash mismatch")
    audit = json.loads(audit_path.read_bytes())
    if audit.get("outputs_sha256", {}).get(source.name) != scope["source_sha256"]:
        raise ValueError(f"{code}: source audit mismatch")
    if scope["end"] != target.isoformat():
        raise ValueError(f"{code}: index end differs from refresh target")
    with source.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    selected = [row for row in rows
                if scope["start"] <= row.get("trade_date", "") <= scope["end"]]
    if len(selected) != scope["bars"]:
        raise ValueError(f"{code}: bar count differs from manifest")
    dates = [row["trade_date"] for row in selected]
    if (not dates or dates != sorted(set(dates)) or dates[0] != scope["start"]
            or dates[-1] != scope["end"]):
        raise ValueError(f"{code}: selected date range differs from manifest")
    if any(row.get("index_code") != code or row.get("source") != "csindex"
           or row.get("price_basis") != "index_level" or float(row["close"]) <= 0
           for row in selected):
        raise ValueError(f"{code}: invalid source identity, price basis or price")
    return {
        "start": scope["start"],
        "end": scope["end"],
        "bars": scope["bars"],
        "priceBasis": "index_level",
        "source": scope["source"],
        "sourceSha256": scope["source_sha256"],
        "sourceAudit": scope["source_audit"],
        "sourceAuditSha256": _sha(audit_path),
        "calendarCheckedFrom": scope.get("calendar_checked_from"),
    }


def _check_etf_series(root: Path, code: str, scope: dict, target: date) -> dict:
    source = root / scope["source"]
    if _sha(source) != scope["source_sha256"]:
        raise ValueError(f"{scope['symbol']}: ETF source hash mismatch")
    if scope["end"] != target.isoformat():
        raise ValueError(f"{scope['symbol']}: ETF end differs from refresh target")
    frame = pd.read_parquet(source)
    dates = frame["date"].dt.strftime("%Y-%m-%d").tolist()
    if (len(dates) != scope["bars"] or dates[0] != scope["start"]
            or dates[-1] != scope["end"] or dates != sorted(set(dates))):
        raise ValueError(f"{scope['symbol']}: ETF range differs from manifest")
    if (not frame["fund_code"].eq(scope["symbol"].split(".")[0]).all()
            or not frame["price_provider"].eq(scope["provider"]).all()
            or not frame["price_endpoint"].eq(scope["endpoint"]).all()
            or not frame["series_price_basis"].eq(scope["price_basis"]).all()
            or not (frame["close"] > 0).all()):
        raise ValueError(f"{scope['symbol']}: ETF source, basis or price mismatch")
    return {
        "symbol": scope["symbol"],
        "name": scope.get("name"),
        "provider": scope["provider"],
        "endpoint": scope["endpoint"],
        "priceBasis": scope["price_basis"],
        "start": scope["start"],
        "end": scope["end"],
        "bars": scope["bars"],
        "source": scope["source"],
        "sourceSha256": scope["source_sha256"],
    }


def manifest_evidence(root: Path, manifest: dict, expected_end: date | None = None) -> dict:
    """Revalidate every admitted ashare-cycle input without touching the network."""
    root = Path(root).resolve()
    target = _target_from_manifest(manifest, expected_end)
    if manifest.get("provider") != "csindex" or manifest.get("price_basis") != "index_level":
        raise ValueError("ashare-cycle manifest contract mismatch")
    indices = {
        code: _check_index_series(root, code, scope, target)
        for code, scope in sorted(manifest["indices"].items())
    }
    etf_overlays = {
        code: _check_etf_series(root, code, scope, target)
        for code, scope in sorted(manifest.get("etf_overlays", {}).items())
    }

    core_cards = None
    dual_innovation = None
    card_scope = manifest.get("core_cards")
    if card_scope:
        card_path = root / card_scope["source"]
        if _sha(card_path) != card_scope["source_sha256"]:
            raise ValueError("core cards source hash mismatch")
        cards = json.loads(card_path.read_bytes())
        stamp = target.strftime("%Y%m%d")
        if cards.get("trade_date") != stamp:
            raise ValueError("core cards trade date mismatch")
        if any(row.get("category") == "broad"
               and (row.get("status") != "AVAILABLE" or row.get("ma200_status") != "OK")
               for row in cards.get("rows", [])):
            raise ValueError("core cards broad index is not fully available")
        core_cards = {
            "tradeDate": stamp,
            "source": card_scope["source"],
            "sourceSha256": card_scope["source_sha256"],
            "provenance": card_scope.get("provenance"),
            "module": cards.get("module"),
            "rows": [{
                "code": row.get("code"),
                "name": row.get("name"),
                "provider": row.get("provider"),
                "status": row.get("status"),
                "sourceTradeDate": row.get("source_trade_date"),
                "ma200Status": row.get("ma200_status"),
            } for row in cards.get("rows", [])],
        }
        supplement_path = root / OUTPUT_DIR_REL / f"dual_innovation_{stamp}.json"
        if not supplement_path.is_file():
            raise ValueError("dual innovation card receipt missing")
        supplement = json.loads(supplement_path.read_bytes())
        if supplement.get("trade_date") != stamp or supplement.get("row", {}).get("code") != "931643":
            raise ValueError("dual innovation card identity/date mismatch")
        dual_innovation = {
            "tradeDate": stamp,
            "source": _rel(supplement_path, root),
            "sourceSha256": _sha(supplement_path),
            "status": supplement.get("row", {}).get("status"),
            "ma200Status": supplement.get("row", {}).get("ma200_status"),
        }

    return {
        "asOf": target.isoformat(),
        "indices": indices,
        "etfOverlays": etf_overlays,
        "coreCards": core_cards,
        "dualInnovationCard": dual_innovation,
    }


def _relativize_core_receipt_paths(root: Path, manifest_path: Path) -> None:
    """Keep core-card evidence portable when a candidate is built in a worktree."""
    manifest = json.loads(manifest_path.read_bytes())
    card_scope = manifest.get("core_cards")
    if not card_scope:
        return
    card_path = root / card_scope["source"]
    cards = json.loads(card_path.read_bytes())
    changed = False
    for receipt in cards.get("input_receipt", {}).values():
        if not isinstance(receipt, dict):
            continue
        raw = receipt.get("snapshot_manifest")
        if not isinstance(raw, str) or not Path(raw).is_absolute():
            continue
        try:
            receipt["snapshot_manifest"] = Path(raw).resolve().relative_to(root.resolve()).as_posix()
            changed = True
        except ValueError:
            continue
    if changed:
        atomic_json(card_path, cards)
        card_scope["source_sha256"] = _sha(card_path)
        atomic_json(manifest_path, manifest)


def refresh_data(
    root: Path = ROOT,
    *,
    manifest_path: Path | None = None,
    as_of: date | None = None,
    now: datetime | None = None,
    allow_tencent: bool = False,
    receipt_path: Path | None = None,
) -> dict:
    """Refresh only ashare-cycle candidate data; never build the product."""
    root = Path(root).resolve()
    manifest = (manifest_path or root / MANIFEST_REL).resolve()
    receipt_path = (receipt_path or root / REFRESH_RECEIPT_REL).resolve()
    now = _normalize_now(now)
    previous = manifest.read_bytes()
    previous_sha = hashlib.sha256(previous).hexdigest()

    from scripts.exploration.a_share_index_technical_analysis import updater

    try:
        target = updater.update(
            root, manifest, as_of, now, allow_tencent=allow_tencent
        )
        _relativize_core_receipt_paths(root, manifest)
        current = manifest.read_bytes()
        data = json.loads(current)
        evidence = manifest_evidence(root, data, expected_end=target)
        receipt = {
            "schemaVersion": 1,
            "productId": PRODUCT_ID,
            "status": "ACCEPTED",
            "asOf": evidence["asOf"],
            "generatedAt": now.isoformat(timespec="seconds"),
            "updateBatch": data.get("update_batch"),
            "manifest": {
                "path": _rel(manifest, root),
                "sha256": hashlib.sha256(current).hexdigest(),
                "previousSha256": previous_sha,
                "changed": current != previous,
            },
            "options": {"tencentFallbackAllowed": bool(allow_tencent)},
            "evidence": evidence,
        }
        atomic_json(receipt_path, receipt)
    except BaseException:
        if manifest.read_bytes() != previous:
            _atomic_write_bytes(manifest, previous)
        raise
    print(f"Updated ashare-cycle data through {target.isoformat()}: {receipt['updateBatch']}")
    print(f"{receipt_path} ({receipt_path.stat().st_size:,} bytes)")
    return receipt


def _run_generator(root: Path, manifest_path: Path, output_path: Path) -> None:
    command = [
        sys.executable,
        str(root / GENERATOR_REL),
        "--repo-root", str(root),
        "--manifest", str(manifest_path),
        "--output", str(output_path),
        "--package",
    ]
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    subprocess.run(command, cwd=root, env=env, check=True)


def _commit_outputs(pairs: list[tuple[Path, Path]], backup_dir: Path) -> None:
    backups: dict[Path, Path] = {}
    replaced: list[Path] = []
    try:
        for _, final in pairs:
            if final.exists():
                backup = backup_dir / final.name
                shutil.copy2(final, backup)
                backups[final] = backup
        for temporary, final in pairs:
            os.replace(temporary, final)
            replaced.append(final)
    except BaseException:
        for final in reversed(replaced):
            backup = backups.get(final)
            if backup is not None and backup.exists():
                os.replace(backup, final)
            else:
                final.unlink(missing_ok=True)
        raise


def build_product(
    root: Path = ROOT,
    *,
    manifest_path: Path | None = None,
    acceptance_path: Path | None = None,
    output_path: Path | None = None,
    receipt_path: Path | None = None,
    now: datetime | None = None,
) -> dict:
    """Build ashare-cycle from accepted data only, with atomic output commit."""
    root = Path(root).resolve()
    manifest = (manifest_path or root / MANIFEST_REL).resolve()
    acceptance_path = (acceptance_path or root / REFRESH_RECEIPT_REL).resolve()
    output_path = (output_path or root / OUTPUT_DIR_REL / HTML_NAME).resolve()
    receipt_path = (receipt_path or root / BUILD_RECEIPT_REL).resolve()
    now = _normalize_now(now)

    manifest_bytes = manifest.read_bytes()
    data = json.loads(manifest_bytes)
    acceptance = json.loads(acceptance_path.read_bytes())
    if acceptance.get("status") != "ACCEPTED":
        raise ValueError("ashare-cycle data acceptance receipt is not ACCEPTED")
    if acceptance.get("manifest", {}).get("sha256") != hashlib.sha256(manifest_bytes).hexdigest():
        raise ValueError("ashare-cycle data manifest differs from the accepted receipt")
    evidence = manifest_evidence(root, data, expected_end=date.fromisoformat(acceptance["asOf"]))
    if evidence["asOf"] != acceptance.get("asOf"):
        raise ValueError("ashare-cycle data manifest and acceptance date mismatch")
    if not data.get("topic"):
        raise ValueError("ashare-cycle manifest is missing topic")

    final_zip = output_path.with_name(f"{data['topic']}.zip")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".ashare-cycle-build-", dir=output_path.parent))
    try:
        staged_html = staging / HTML_NAME
        _run_generator(root, manifest, staged_html)
        staged_zip = staging / final_zip.name
        if not staged_html.is_file() or not staged_zip.is_file():
            raise ValueError("ashare-cycle generator did not produce HTML and ZIP outputs")
        html_text = staged_html.read_text(encoding="utf-8", errors="ignore")
        if evidence["asOf"] not in html_text:
            raise ValueError("ashare-cycle output does not contain the accepted data date")
        outputs = {}
        for name, path in (("html", staged_html), ("zip", staged_zip)):
            outputs[name] = {
                "path": _rel(output_path if name == "html" else final_zip, root),
                "sha256": _sha(path),
                "bytes": path.stat().st_size,
            }
        receipt = {
            "schemaVersion": 1,
            "productId": PRODUCT_ID,
            "status": "BUILT",
            "asOf": evidence["asOf"],
            "generatedAt": now.isoformat(timespec="seconds"),
            "model": "offline_product_build",
            "input": {
                "manifest": {"path": _rel(manifest, root), "sha256": hashlib.sha256(manifest_bytes).hexdigest()},
                "acceptance": {
                    "path": _rel(acceptance_path, root),
                    "sha256": _sha(acceptance_path),
                    "asOf": acceptance["asOf"],
                },
                "asOf": evidence["asOf"],
                "dataSummary": {
                    "indices": sorted(evidence["indices"]),
                    "etfOverlays": sorted(evidence["etfOverlays"]),
                    "coreCardsAvailable": bool(evidence["coreCards"]),
                },
            },
            "generator": {
                "entrypoint": GENERATOR_REL.as_posix(),
                "sha256": _sha(root / GENERATOR_REL),
            },
            "outputs": outputs,
            "networkUsed": False,
        }
        staged_receipt = staging / receipt_path.name
        staged_receipt.write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        backup_dir = staging / "previous"
        backup_dir.mkdir()
        _commit_outputs(
            [
                (staged_html, output_path),
                (staged_zip, final_zip),
                (staged_receipt, receipt_path),
            ],
            backup_dir,
        )
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    print(f"Built {output_path} ({output_path.stat().st_size:,} bytes), data through {evidence['asOf']}")
    print(f"{final_zip} ({final_zip.stat().st_size:,} bytes)")
    print(f"{receipt_path} ({receipt_path.stat().st_size:,} bytes)")
    return receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_refresh = sub.add_parser("refresh", help="refresh only ashare-cycle candidate data")
    p_refresh.add_argument("--as-of", type=date.fromisoformat, help="Shanghai reference date; target is the prior session")
    p_refresh.add_argument("--tencent-fallback", action="store_true",
                           help="explicitly allow the existing ashare-cycle Tencent backup source")
    p_build = sub.add_parser("build", help="build the product offline from accepted data")
    p_build.add_argument("--manifest", type=Path)
    p_build.add_argument("--acceptance", type=Path)
    p_build.add_argument("--output", type=Path)
    p_build.add_argument("--receipt", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "refresh":
            refresh_data(as_of=args.as_of, allow_tencent=args.tencent_fallback)
        else:
            build_product(
                manifest_path=args.manifest,
                acceptance_path=args.acceptance,
                output_path=args.output,
                receipt_path=args.receipt,
            )
    except Exception as exc:
        print(f"ashare-cycle {args.command} failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
