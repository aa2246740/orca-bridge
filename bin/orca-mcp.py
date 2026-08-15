#!/usr/bin/env python3
"""stdio MCP server: thin wrapper around the local `orca` CLI."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from orca_bridge import err, handle_rpc  # noqa: E402


# Current MCP SDK / Hermes speak newline JSON-RPC. Older clients use LSP
# Content-Length. Match the first frame and keep that framing for the session.
_framing = "newline"


def _read_message() -> dict[str, Any] | None:
    global _framing
    line = sys.stdin.buffer.readline()
    if not line:
        return None
    stripped = line.lstrip()
    if stripped.startswith(b"{") or stripped.startswith(b"["):
        _framing = "newline"
        return json.loads(line.decode("utf-8"))
    header_size = None
    while True:
        if line in (b"\r\n", b"\n"):
            break
        if line.lower().startswith(b"content-length:"):
            header_size = int(line.split(b":", 1)[1].strip())
        line = sys.stdin.buffer.readline()
        if not line:
            return None
    if header_size is None:
        return None
    body = sys.stdin.buffer.read(header_size)
    if not body:
        return None
    _framing = "lsp"
    return json.loads(body.decode("utf-8"))


def _write_message(payload: dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if _framing == "lsp":
        sys.stdout.buffer.write(f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii"))
        sys.stdout.buffer.write(raw)
    else:
        sys.stdout.buffer.write(raw + b"\n")
    sys.stdout.buffer.flush()


def main() -> int:
    while True:
        try:
            msg = _read_message()
        except Exception as exc:  # noqa: BLE001 — keep the MCP loop alive
            _write_message(err(None, -32700, f"parse error: {exc}"))
            continue
        if msg is None:
            return 0
        reply = handle_rpc(msg)
        if reply is not None:
            _write_message(reply)


if __name__ == "__main__":
    raise SystemExit(main())
