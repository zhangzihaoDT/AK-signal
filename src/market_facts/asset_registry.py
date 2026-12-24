"""Read-only inventory. Only an explicit delivery root enables asset presence checks."""

import argparse
from pathlib import Path
import re
import sys

import yaml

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
            require_path(root, relative(asset[key]))
        path = relative(asset["storage"], pattern=True)
        if path in paths:
            raise ValueError(f"{name}: duplicate storage with {paths[path]}")
        if path.startswith(("config/", ".agents/")):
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
            if kind in ("runtime", "external"):
                if (
                    name in assets
                    or not isinstance(dep.get("source"), str)
                    or not dep["source"].strip()
                ):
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
