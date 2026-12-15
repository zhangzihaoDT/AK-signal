"""Admission checks for isolated candidates and formally published assets."""
from __future__ import annotations

from pathlib import Path

from .identity import CANDIDATE_ROOT
from .io import read_json, sha256


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _display_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return str(path.resolve())


def _validate_candidate(manifest_path: Path, root: Path, manifest: dict) -> dict:
    receipt_path = manifest_path.parent / "acceptance_receipt.json"
    if receipt_path.is_symlink() or not receipt_path.is_file():
        raise ValueError("candidate acceptance receipt missing")
    receipt = read_json(receipt_path)
    if receipt.get("status") != "ACCEPTED":
        raise ValueError("candidate acceptance receipt is not ACCEPTED")
    if receipt.get("full_history_status") != "COMPLETE":
        raise ValueError("candidate full-history acceptance is not COMPLETE")

    item = next(
        (row for row in manifest.get("instruments", [])
         if row.get("symbol") == receipt.get("code")),
        None,
    )
    if item is None:
        raise ValueError("candidate receipt symbol does not match Manifest")
    candidate = receipt.get("candidate") or {}
    manifest_digest = sha256(manifest_path)
    if candidate.get("manifest_sha256") != manifest_digest:
        raise ValueError("candidate receipt Manifest digest mismatch")
    if candidate.get("prices_sha256") != item.get("prices_sha256"):
        raise ValueError("candidate receipt prices digest summary mismatch")
    prices_path = (manifest_path.parent / item.get("prices_csv", "")).resolve()
    if (not prices_path.is_relative_to(manifest_path.parent)
            or not prices_path.is_file()
            or sha256(prices_path) != item.get("prices_sha256")):
        raise ValueError("candidate price file digest mismatch")
    evidence = manifest.get("evidence_audit") or {}
    evidence_path = (manifest_path.parent / evidence.get("file", "")).resolve()
    if (not evidence_path.is_relative_to(manifest_path.parent)
            or not evidence_path.is_file()
            or candidate.get("evidence_audit_sha256") != evidence.get("sha256")
            or sha256(evidence_path) != evidence.get("sha256")):
        raise ValueError("candidate receipt evidence digest summary mismatch")

    expected_manifest = candidate.get("manifest")
    if not isinstance(expected_manifest, str) or not expected_manifest:
        raise ValueError("candidate receipt Manifest path missing")
    try:
        if (root / expected_manifest).resolve() != manifest_path:
            raise ValueError("candidate receipt points to a different Manifest")
    except (OSError, RuntimeError) as exc:
        raise ValueError("candidate receipt Manifest path is invalid") from exc
    expected_directory = candidate.get("directory")
    if not isinstance(expected_directory, str) or not expected_directory:
        raise ValueError("candidate receipt directory missing")
    if (root / expected_directory).resolve() != manifest_path.parent:
        raise ValueError("candidate receipt points to a different candidate directory")
    if receipt.get("code") != item.get("symbol"):
        raise ValueError("candidate receipt code does not match Manifest")
    if receipt.get("symbol") != item.get("provider_symbol"):
        raise ValueError("candidate receipt provider symbol does not match Manifest")
    if (receipt.get("source_window_start") != item.get("source_window_start")
            or receipt.get("source_window_end") != item.get("source_window_end")
            or receipt.get("price_basis") != item.get("price_basis")
            or receipt.get("adjustment_method") != item.get("adjustment_method")
            or receipt.get("price_rows") != item.get("trade_days")
            or receipt.get("first_trade_date") != item.get("first_trade_date")
            or receipt.get("last_trade_date") != item.get("last_trade_date")
            or receipt.get("corporate_action_status")
            != item.get("corporate_action_status")):
        raise ValueError("candidate receipt asset summary mismatch")
    if receipt.get("corporate_action_history_coverage") != "PASS":
        raise ValueError("candidate receipt corporate-action evidence did not PASS")
    if receipt.get("unexplained_missing_sessions") != 0:
        raise ValueError("candidate receipt has unexplained missing sessions")
    if receipt.get("unexplained_adjustment_differences") != 0:
        raise ValueError("candidate receipt has unexplained adjustment differences")
    untouched = receipt.get("latest_untouched") or {}
    if (not untouched.get("manifest_sha256")
            or untouched.get("manifest_sha256")
            != untouched.get("manifest_sha256_after")):
        raise ValueError("candidate receipt reports a changed published latest asset")
    return {
        "kind": "candidate",
        "status": receipt["status"],
        "receipt": _display_path(receipt_path, root),
        "receipt_sha256": sha256(receipt_path),
    }


def _validate_published(manifest_path: Path, root: Path, manifest: dict) -> dict:
    version_dir = manifest_path.parent.parent
    release_path = version_dir / "release.json"
    if not release_path.is_file():
        raise ValueError("published release receipt missing")
    release = read_json(release_path)
    if release.get("status") != "ACCEPTED":
        raise ValueError("published release is not ACCEPTED")
    if (release.get("files") or {}).get("asset/manifest.json") != sha256(manifest_path):
        raise ValueError("published release manifest digest mismatch")
    target = manifest.get("as_of") or manifest.get("completed_through")
    if release.get("trade_date") != target:
        raise ValueError("published release trade_date does not match Manifest")
    return {
        "kind": "published",
        "status": release["status"],
        "receipt": _display_path(release_path, root),
        "receipt_sha256": sha256(release_path),
        "receipt_data": {
            "status": release.get("status"),
            "trade_date": release.get("trade_date"),
            "source_version": release.get("source_version"),
        },
    }


def validate_asset_admission(manifest_path: Path, *, root: Path) -> dict:
    """Require a valid candidate acceptance receipt or published release receipt."""
    root = Path(root).resolve()
    manifest_path = Path(manifest_path).resolve()
    if not manifest_path.is_file():
        raise ValueError(f"asset Manifest missing: {manifest_path}")
    manifest = read_json(manifest_path)
    candidate_root = (root / CANDIDATE_ROOT).resolve()
    if _inside(manifest_path, candidate_root):
        return _validate_candidate(manifest_path, root, manifest)
    if manifest_path.parent.name == "asset":
        return _validate_published(manifest_path, root, manifest)
    raise ValueError("asset has no recognized candidate or published admission receipt")


__all__ = ["validate_asset_admission"]
