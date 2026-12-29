"""Command line entry for the AKsignal V2.1 local web service."""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

from .server import DEFAULT_HOST, DEFAULT_PORT, create_server


def _check(url: str, timeout: float = 5.0) -> int:
    target = url.rstrip("/") + "/api/health"
    try:
        with urllib.request.urlopen(target, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        print(f"AKsignal web check failed: {target}: {exc}", file=sys.stderr)
        return 1
    if not payload.get("ok"):
        print(f"AKsignal web check failed: not ok: {payload}", file=sys.stderr)
        return 1
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.webapp",
        description="AKsignal V2.1 read-only local web service (default http://localhost:8765)",
    )
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="AKsignal delivery root holding VERSION, config/ and data/ (default: repo root)",
    )
    parser.add_argument(
        "--check",
        metavar="URL",
        default=None,
        help="GET <URL>/api/health, print the JSON and exit instead of serving",
    )
    args = parser.parse_args(argv)
    if args.check:
        return _check(args.check)
    root = (args.root or Path(__file__).resolve().parents[2]).resolve()
    try:
        server = create_server(root, args.host, args.port)
    except OSError as exc:
        print(
            f"AKsignal web: cannot bind http://{args.host}:{args.port}: {exc}",
            file=sys.stderr,
        )
        return 1
    display_host = "localhost" if args.host in ("127.0.0.1", "::1") else args.host
    print(
        f"AKsignal V2.1 local web service: http://{display_host}:{args.port}/ (root={root})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
