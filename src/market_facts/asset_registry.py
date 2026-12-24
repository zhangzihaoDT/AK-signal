"""Read-only inventory. Only an explicit delivery root enables asset presence checks."""

import argparse
from pathlib import Path
import re
import sys

import yaml

from src.common.registry_dependency import dependency_error

ROOT = Path(__file__).resolve().parents[2]
FIELDS = set(
    "id name status owner source_contract storage reader producer publication retention".split()
)


def relative(value, *, pattern=False):
    if (
        not isinstance(value, str)
        or not value.strip()
        or value.startswith("/")
        or "\\" in value
        or any(c in value for c in "?[]")
        or any(
            p in ("", ".", "..") or ("*" in p and (not pattern or p != "*"))
            for p in value.split("/")
        )
    ):
        raise ValueError(f"invalid relative path: {value!r}")
    return value


def require_path(root, path):
    # Expand one segment at a time. Never traverse a symlink outside the selected root.
    parents = [root]
    for part in path.split("/"):
        found = []
        for parent in parents:
            for candidate in parent.glob("*") if part == "*" else [parent / part]:
                target = candidate.resolve()
                if not target.is_relative_to(root):
                    raise ValueError(f"path escapes root: {path}")
                if target.exists():
                    found.append(target)
        parents = found
    if not parents:
        raise ValueError(f"missing path: {path}")


def require_definition(root, value, *, owner):
    """Only static entry points. Reject links before following any component."""
    path = Path(relative(value))
    prefix = path.parts[0]
    allowed = (
        value == "data/README.md"
        or (prefix in ("src", "scripts") and path.suffix in (".py", ".md"))
        or (prefix == "docs" and path.suffix == ".md")
        or (prefix == "config" and path.suffix in (".yaml", ".json"))
        or (path.parts[:2] == (".agents", "skills") and path.name == "SKILL.md")
    )
    if owner and not path.suffix:
        if prefix == "src" and len(path.parts) > 1:
            path /= "__init__.py"
            allowed = True
        elif path.parts[:2] == (".agents", "skills") and len(path.parts) == 3:
            path /= "SKILL.md"
            allowed = True
    if not allowed or any(
        part.startswith(".") or part in {"latest", "private", "runtime"}
        for part in path.parts[1:]
    ):
        raise ValueError(f"unsupported definition: {value}")
    current = root
    for part in path.parts:
        current /= part
        if current.is_symlink():
            raise ValueError(f"linked definition: {value}")
    if not current.is_file():
        raise ValueError(f"missing definition: {value}")


def check_watchlist(delivery, path):
    from .etf_adjusted.identity import WATCHLIST_STATE, latest_asset_dir

    if path != (WATCHLIST_STATE / "latest").as_posix():
        raise ValueError("unexpected watchlist storage")
    if delivery is None:
        return
    require_path(delivery, path)
    state = delivery / WATCHLIST_STATE
    versions = state / "versions"
    target = (state / "latest").resolve()
    if versions.resolve() != versions or target.parent != versions:
        raise ValueError("watchlist latest must point directly into versions")
    manifest = target / "asset/manifest.json"
    if manifest.resolve() != manifest:
        raise ValueError("redirected watchlist manifest")
    latest_asset_dir(delivery)


def rows(document, key):
    if (
        not isinstance(document, dict)
        or document.get("schema_version") != 1
        or not isinstance(document.get(key), list)
        or not document[key]
    ):
        raise ValueError(f"invalid {key} document")
    seen = set()
    for row in document[key]:
        name = row.get("id") if isinstance(row, dict) else None
        if (
            not isinstance(name, str)
            or not re.fullmatch("[a-z0-9]+(-[a-z0-9]+)*", name)
            or name in seen
        ):
            raise ValueError(f"invalid or duplicate {key} id: {name}")
        seen.add(name)
        yield name, row


def inventory(catalog, products, root=ROOT, delivery=None):
    root = root.resolve(strict=True)
    if delivery is not None:
        delivery = delivery.resolve(strict=True)
    assets, paths, consumers = {}, {}, {}
    for name, asset in rows(catalog, "assets"):
        if set(asset) != FIELDS or not all(
            isinstance(v, str) and v.strip() for v in asset.values()
        ):
            raise ValueError(f"{name}: incomplete or unexpected fields")
        if asset["status"] not in ("active", "retained", "retired"):
            raise ValueError(f"{name}: invalid status")
        for key in ("owner", "source_contract"):
            require_definition(root, asset[key], owner=key == "owner")
        path = relative(asset["storage"], pattern=True)
        if path in paths:
            raise ValueError(f"{name}: duplicate storage with {paths[path]}")
        if name == "etf-watchlist-adjusted-750k":
            check_watchlist(None if asset["status"] == "retired" else delivery, path)
        elif path.startswith(("config/", ".agents/")):
            require_path(root, path)
        elif not path.startswith(("data/", "scripts/")):
            raise ValueError(f"{name}: unsupported storage root")
        elif delivery is not None and asset["status"] != "retired":
            require_path(delivery, path)
        assets[name], paths[path], consumers[name] = asset, name, []

    for product, row in rows(products, "products"):
        deps = row.get("data_dependencies")
        if not isinstance(deps, list):
            raise ValueError(f"{product}: missing dependencies")
        for dep in deps:
            if not isinstance(dep, dict) or not isinstance(dep.get("id"), str):
                raise ValueError(f"{product}: invalid dependency")
            name, kind = dep["id"], dep.get("kind")
            problem = dependency_error(dep)
            if problem:
                raise ValueError(f"{product}: {problem}")
            if kind in ("runtime", "external"):
                if name in assets:
                    raise ValueError(f"{product}: invalid source for {name}")
                continue
            path = relative(dep.get("path"), pattern=True)
            calendar = (
                path.startswith("config/market_calendars/")
                or path == "config/a_share_calendar.json"
            )
            if kind == "config" and not calendar and name not in assets and path not in paths:
                if not path.startswith("config/"):
                    raise ValueError(f"{product}: invalid config path")
                require_path(root, path)
                continue
            if (
                kind != ("config" if calendar else "asset")
                or paths.get(path) != name
                or assets[name]["status"] == "retired"
                or product in consumers[name]
            ):
                raise ValueError(f"{product}: invalid asset reference {name} ({path})")
            consumers[name].append(product)
    return assets, consumers


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("list", "check"))
    parser.add_argument("--delivery-root", type=Path)
    args = parser.parse_args()
    try:
        assets, consumers = inventory(
            yaml.safe_load((ROOT / "config/data_assets.yaml").read_text()),
            yaml.safe_load((ROOT / "config/research_products.yaml").read_text()),
            delivery=args.delivery_root,
        )
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"Asset check failed: {exc}", file=sys.stderr)
        return 1
    if args.action == "list":
        for name, asset in assets.items():
            print(f"{name}  {asset['status']}  {asset['name']}")
            for key in (
                "owner",
                "source_contract",
                "storage",
                "reader",
                "producer",
                "publication",
                "retention",
            ):
                print(f"  {key}: {asset[key]}")
            print("  products:", ", ".join(consumers[name]) or "—")
    else:
        mode = "definitions + delivery paths" if args.delivery_root else "definitions only"
        print(f"Asset check OK: {len(assets)} assets ({mode})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
