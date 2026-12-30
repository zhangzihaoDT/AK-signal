"""Read-only HTTP server for the AKsignal V2.1 local web service."""
from __future__ import annotations

import json
import mimetypes
import sys
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import quote, unquote, urlsplit

from src.research import etf_watchlist_progress

from . import catalog, render

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}

_CONTENT_TYPES = {
    ".json": "application/json",
    ".js": "application/javascript",
    ".mjs": "application/javascript",
    ".svg": "image/svg+xml",
    ".csv": "text/csv",
    ".md": "text/markdown",
}


class AksignalHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], root: Path):
        self.root = Path(root).resolve()
        self.loopback_only = str(address[0]).lower() in LOOPBACK_HOSTS
        super().__init__(address, RequestHandler)


def _content_type(path: Path) -> str:
    suffix = path.suffix.lower()
    guessed = _CONTENT_TYPES.get(suffix) or mimetypes.guess_type(path.name)[0]
    value = guessed or "application/octet-stream"
    if value.startswith("text/") or value in (
        "application/json",
        "application/javascript",
        "image/svg+xml",
    ):
        value += "; charset=utf-8"
    return value


class RequestHandler(BaseHTTPRequestHandler):
    server_version = "AKsignalWeb/2.1"
    protocol_version = "HTTP/1.1"
    server: AksignalHTTPServer

    # ── HTTP verbs ──────────────────────────────────────────────────────────

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._send_body = True
        self._dispatch()

    def do_HEAD(self) -> None:  # noqa: N802
        self._send_body = False
        self._dispatch()

    def _method_not_allowed(self) -> None:
        self._send_body = True
        self._json(
            HTTPStatus.METHOD_NOT_ALLOWED,
            {"error": "method_not_allowed", "allow": "GET, HEAD"},
            headers={"Allow": "GET, HEAD"},
        )

    do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _method_not_allowed

    # ── Dispatch ────────────────────────────────────────────────────────────

    def _dispatch(self) -> None:
        if not self._host_allowed():
            self._html(
                HTTPStatus.FORBIDDEN,
                "拒绝访问",
                "Host 必须是本机回环地址（localhost / 127.0.0.1）。",
            )
            return
        try:
            self._route(unquote(urlsplit(self.path).path))
        except catalog.product_registry.RegistryError as exc:
            self._html(HTTPStatus.INTERNAL_SERVER_ERROR, "Registry 无法读取", str(exc))
        except Exception:  # noqa: BLE001 - a request must never kill the server
            traceback.print_exc(file=sys.stderr)
            self._html(HTTPStatus.INTERNAL_SERVER_ERROR, "服务处理失败", "请查看服务日志。")

    def _route(self, path: str) -> None:
        if path in ("", "/"):
            snapshot = catalog.build_snapshot(self.server.root)
            self._html(HTTPStatus.OK, body=render.render_catalog(snapshot).encode("utf-8"))
            return
        if path == "/api/health":
            snapshot = catalog.build_snapshot(self.server.root)
            self._json(HTTPStatus.OK, {
                "ok": True,
                "service": snapshot["service"],
                "version": snapshot["version"],
                "api_contract": snapshot["api_contract"],
                "generated_at": snapshot["generated_at"],
                "expected_as_of": snapshot["expected_as_of"],
                "counts": snapshot["counts"],
            })
            return
        if path == "/api/products":
            self._json(HTTPStatus.OK, catalog.build_snapshot(self.server.root))
            return
        progress_path = f"/api/products/{etf_watchlist_progress.PRODUCT_ID}/progress"
        if path == progress_path:
            detail = catalog.build_product_detail(
                self.server.root, etf_watchlist_progress.PRODUCT_ID,
            )
            progress = detail.get("watchlist_progress") if detail else None
            if detail is None:
                self._json(HTTPStatus.NOT_FOUND, {
                    "error": "product_not_found", "id": etf_watchlist_progress.PRODUCT_ID,
                })
            elif progress is None:
                self._json(HTTPStatus.NOT_FOUND, {"error": "progress_unavailable"})
            else:
                self._json(HTTPStatus.OK, progress)
            return
        shadow_api = f"/api/products/{etf_watchlist_progress.PRODUCT_ID}/anchor-close"
        if path == shadow_api:
            summary = self.server.root / etf_watchlist_progress.ANCHOR_SHADOW_JSON
            if not summary.is_file():
                self._json(HTTPStatus.NOT_FOUND, {"error": "anchor_close_report_unavailable"})
            else:
                try:
                    self._json(HTTPStatus.OK, json.loads(summary.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    self._json(HTTPStatus.INTERNAL_SERVER_ERROR,
                               {"error": "anchor_close_report_invalid"})
            return
        if path.startswith("/api/products/"):
            product_id = path[len("/api/products/"):].strip("/")
            detail = catalog.build_product_detail(self.server.root, product_id)
            if detail is None:
                self._json(HTTPStatus.NOT_FOUND, {
                    "error": "product_not_found", "id": product_id,
                })
            else:
                self._json(HTTPStatus.OK, detail)
            return
        if path.startswith("/products/"):
            self._serve_product(path[len("/products/"):])
            return
        if path == "/favicon.ico":
            self._respond(HTTPStatus.NO_CONTENT, b"", "image/x-icon")
            return
        self._html(HTTPStatus.NOT_FOUND, "页面不存在", "请从研究产品目录进入。")

    # ── Product artifacts ───────────────────────────────────────────────────

    def _serve_product(self, remainder: str) -> None:
        if not remainder:
            self._html(HTTPStatus.NOT_FOUND, "产品不存在", "请从研究产品目录进入。")
            return
        if "/" not in remainder:
            target = f"/products/{quote(remainder, safe='-_.~')}/"
            self._respond(
                HTTPStatus.PERMANENT_REDIRECT,
                b"",
                "text/plain; charset=utf-8",
                headers={"Location": target},
            )
            return
        product_id, _, relative = remainder.partition("/")
        snapshot = catalog.build_snapshot(self.server.root)
        item = next((entry for entry in snapshot["products"] if entry["id"] == product_id), None)
        if item is None:
            self._html(HTTPStatus.NOT_FOUND, "产品不存在", f"Registry 中没有产品 {product_id}。")
            return
        if (product_id == etf_watchlist_progress.PRODUCT_ID
                and (relative == "anchor-close" or relative.startswith("anchor-close/"))):
            self._serve_anchor_shadow(relative)
            return
        if not item.get("artifact"):
            detail = item.get("artifact_error") or "该产品当前没有已验收的产物。"
            self._html(HTTPStatus.NOT_FOUND, "产物不可用", detail)
            return
        artifact = (self.server.root / str(item["artifact"])).resolve()
        if relative == "":
            self._serve_file(artifact)
            return
        if "\\" in relative or "\x00" in relative:
            self._html(HTTPStatus.NOT_FOUND, "文件不存在", "路径无效。")
            return
        base = artifact.parent.resolve()
        candidate = (base / relative).resolve()
        try:
            candidate.relative_to(base)
        except ValueError:
            self._html(HTTPStatus.NOT_FOUND, "文件不存在", "该文件不在已登记产物的目录内。")
            return
        if not candidate.is_file():
            self._html(HTTPStatus.NOT_FOUND, "文件不存在", "该文件不在已登记产物的目录内。")
            return
        self._serve_file(candidate)

    def _serve_anchor_shadow(self, relative: str) -> None:
        name = relative[len("anchor-close"):].lstrip("/")
        if name in {"", "index.html"}:
            name = "validation.html"
        if name not in {"validation.html", "validation.json"}:
            self._html(HTTPStatus.NOT_FOUND, "文件不存在", "影子校验看板没有该文件。")
            return
        base = (self.server.root / etf_watchlist_progress.ANCHOR_SHADOW_DIR).resolve()
        candidate = (base / name).resolve()
        try:
            candidate.relative_to(base)
        except ValueError:
            self._html(HTTPStatus.NOT_FOUND, "文件不存在", "影子校验看板路径无效。")
            return
        if not candidate.is_file():
            self._html(
                HTTPStatus.NOT_FOUND, "影子校验看板尚未生成",
                "先运行影子入库与比对；该看板不参与正式发布。",
            )
            return
        self._serve_file(candidate)

    def _serve_file(self, path: Path) -> None:
        root = self.server.root
        try:
            resolved = path.resolve()
            resolved.relative_to(root)
        except (OSError, ValueError):
            self._html(HTTPStatus.NOT_FOUND, "文件不存在", "该文件不在 AKsignal 交付根内。")
            return
        try:
            body = resolved.read_bytes()
        except OSError:
            self._html(HTTPStatus.NOT_FOUND, "文件不可读取", "该文件当前无法读取。")
            return
        self._respond(HTTPStatus.OK, body, _content_type(resolved))

    # ── Response helpers ────────────────────────────────────────────────────

    def _respond(
        self,
        status: int,
        body: bytes = b"",
        content_type: str = "text/plain; charset=utf-8",
        headers: Mapping[str, str] | None = None,
    ) -> None:
        self.send_response(int(status))
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if getattr(self, "_send_body", True) and body:
            self.wfile.write(body)

    def _html(self, status: int, title: str = "", message: str = "",
              body: bytes | None = None) -> None:
        if body is None:
            body = render.render_message(title, message).encode("utf-8")
        self._respond(status, body, "text/html; charset=utf-8")

    def _json(self, status: int, payload: Any,
              headers: Mapping[str, str] | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self._respond(status, body, "application/json; charset=utf-8", headers)

    def _host_allowed(self) -> bool:
        if not self.server.loopback_only:
            return True
        header = self.headers.get("Host", "")
        try:
            host = urlsplit("//" + header).hostname
        except ValueError:
            return False
        return (host or "").lower() in LOOPBACK_HOSTS

    # ── Access log ──────────────────────────────────────────────────────────

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        sys.stderr.write(
            f"{self.log_date_time_string()} {self.address_string()} {format % args}\n"
        )


def create_server(
    root: Path | str | None = None,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
) -> AksignalHTTPServer:
    """Create (but do not start) the read-only AKsignal web server."""
    base = Path(root).resolve() if root is not None else catalog.product_registry.ROOT
    return AksignalHTTPServer((host, port), base)
