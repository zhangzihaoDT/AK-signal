"""Archived HTTP helpers shared by official disclosure and price sources."""
from __future__ import annotations

import json
from pathlib import Path
import time
from uuid import uuid4

import requests

from ..io import checked_archive, read_json, rel, sha256, utc_now, write_json

HEADERS = {"User-Agent": "Mozilla/5.0"}
CN_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Origin": "https://www.cninfo.com.cn",
    "Referer": "https://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure/list/search",
    "X-Requested-With": "XMLHttpRequest",
}


class OfflineSession:
    """A requests-like session that fails clearly when an archive is missing."""

    def get(self, *args, **kwargs):
        raise RuntimeError("offline mode: required archived response is missing")

    def post(self, *args, **kwargs):
        raise RuntimeError("offline mode: required archived response is missing")

    def request(self, *args, **kwargs):
        raise RuntimeError("offline mode: required archived response is missing")


def archive_request(
    session,
    archive_dir: Path,
    ledger: dict,
    key: str,
    method: str,
    url: str,
    *,
    data=None,
    headers=None,
    relative: str,
    offline: bool = False,
    timeout=(5, 20),
    attempts: int = 3,
    interval: float = 0.0,
):
    """Reuse a verified archived response or fetch and archive a new one."""
    archive_dir = Path(archive_dir)
    target = archive_dir / relative
    existing = ledger.get(key)
    if existing:
        if existing.get("http_status") != 200 or existing.get("status") != "OK":
            raise ValueError(f"archived request is not OK: {key}")
        if not target.is_file() or sha256(target) != existing.get("sha256"):
            raise ValueError(f"archived response missing or changed: {key}")
        if existing.get("url") != url or existing.get("data") != data:
            raise ValueError(f"archived request changed: {key}")
        return target.read_bytes(), existing
    if offline:
        raise ValueError(f"offline archive missing for {key}")
    last_error = None
    for attempt in range(attempts):
        if attempt:
            time.sleep(2 ** attempt)
        started = time.monotonic()
        record = {
            "url": url,
            "data": data,
            "http_status": None,
            "status": "ERROR",
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }
        try:
            response = session.request(
                method, url, headers=headers, timeout=timeout,
                **({"data": data} if method == "POST" else {"params": data}),
            )
            record.update(
                http_status=response.status_code,
                bytes=len(response.content),
                elapsed_seconds=round(time.monotonic() - started, 3),
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(response.content)
            record.update(response=relative, sha256=sha256(target))
            if response.status_code == 200:
                record["status"] = "OK"
                ledger[key] = record
                if interval:
                    time.sleep(interval)
                return response.content, record
            last_error = f"HTTP_{response.status_code}"
        except requests.RequestException as exc:
            last_error = type(exc).__name__
            record["error_type"] = last_error
        record["elapsed_seconds"] = round(time.monotonic() - started, 3)
        ledger[key] = record
        if interval:
            time.sleep(interval)
    raise ValueError(f"request failed for {key}: {last_error}")


def fetch_http(out: Path, session: requests.Session, ledger: dict, key: str,
               method: str, url: str, *, data=None, headers=None,
               interval: float, attempts: int = 3, suffix: str = ".bin") -> dict:
    history = ledger.setdefault(key, [])
    if history and history[-1].get("status") == "OK":
        saved = history[-1]
        if (saved.get("url"), saved.get("data")) != (url, data):
            raise ValueError(f"cached request changed: {key}")
        checked_archive(out, saved["response"], saved["sha256"])
        return saved
    for retry in range(attempts):
        if retry:
            time.sleep(2 ** retry)
        started = time.monotonic()
        record = {"url": url, "data": data, "started_at": utc_now(),
                  "http_status": None, "status": "ERROR"}
        try:
            kwargs = {"params" if method == "GET" else "data": data}
            response = session.request(method, url, headers=headers,
                                       timeout=(5, 20), **kwargs)
            record.update(http_status=response.status_code,
                          elapsed_seconds=round(time.monotonic() - started, 3))
            path = out / "actions/raw" / f"{key}.{uuid4().hex}{suffix}"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(response.content)
            record.update(response=rel(path, out), sha256=sha256(path), bytes=len(response.content))
            if response.ok:
                record["status"] = "OK"
            if response.status_code in {403, 429}:
                record["retry_after"] = response.headers.get("Retry-After")
        except requests.RequestException as exc:
            record["error_type"] = type(exc).__name__
        record["elapsed_seconds"] = round(time.monotonic() - started, 3)
        history.append(record)
        write_json(out / "actions/transport.json", ledger)
        time.sleep(interval)
        if record.get("status") == "OK":
            return record
    return history[-1]


def decode_json_capture(out: Path, record: dict):
    checked_archive(out, record["response"], record["sha256"])
    return read_json(out / record["response"])


__all__ = [
    "CN_HEADERS",
    "HEADERS",
    "OfflineSession",
    "archive_request",
    "decode_json_capture",
    "fetch_http",
]
