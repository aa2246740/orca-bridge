#!/usr/bin/env python3
"""Streamable-HTTP MCP for Grok Bot. Binds localhost. Requires a bearer token."""

from __future__ import annotations

import json
import os
import secrets
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from orca_bridge import err, handle_rpc  # noqa: E402

HOST = os.environ.get("ORCA_BRIDGE_HOST", "127.0.0.1")
PORT = int(os.environ.get("ORCA_BRIDGE_PORT", "8765"))
TOKEN = os.environ.get("ORCA_BRIDGE_TOKEN", "").strip()


def _authorized(handler: BaseHTTPRequestHandler) -> bool:
    if not TOKEN:
        return False
    header = handler.headers.get("Authorization", "")
    if header == f"Bearer {TOKEN}":
        return True
    alt = handler.headers.get("X-Orca-Bridge-Token", "")
    return alt == TOKEN


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: object) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, payload: object, extra: dict[str, str] | None = None) -> None:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send(status, raw, "application/json", extra)

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in ("/health", "/"):
            self._json(200, {"ok": True, "name": "orca-bridge"})
            return
        self._json(404, {"error": "not found"})

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path not in ("/mcp", "/"):
            self._json(404, {"error": "not found"})
            return
        if not _authorized(self):
            self._json(401, {"error": "unauthorized"})
            return
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0 or length > 2_000_000:
            self._json(400, {"error": "invalid content-length"})
            return
        raw = self.rfile.read(length)
        try:
            msg = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._json(400, err(None, -32700, f"parse error: {exc}"))
            return
        extra = {"Mcp-Session-Id": self.headers.get("Mcp-Session-Id") or str(uuid.uuid4())}
        if isinstance(msg, list):
            replies = [handle_rpc(item) for item in msg if isinstance(item, dict)]
            payload = [item for item in replies if item is not None]
            self._json(200, payload, extra)
            return
        if not isinstance(msg, dict):
            self._json(400, err(None, -32600, "invalid request"))
            return
        reply = handle_rpc(msg)
        if reply is None:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            for key, value in extra.items():
                self.send_header(key, value)
            self.end_headers()
            return
        self._json(200, reply, extra)


def main() -> int:
    if not TOKEN:
        generated = secrets.token_urlsafe(32)
        sys.stderr.write(
            "ORCA_BRIDGE_TOKEN is unset. Refusing to start an unauthenticated control plane.\n"
            f"Example: export ORCA_BRIDGE_TOKEN={generated}\n"
        )
        return 2
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    sys.stderr.write(f"orca-bridge HTTP MCP on http://{HOST}:{PORT}/mcp\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
