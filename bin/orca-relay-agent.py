#!/usr/bin/env python3
"""Outbound Mac agent: pull Grok Bot MCP jobs and run local `orca`."""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from orca_bridge import call_tool  # noqa: E402


def _load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key and key not in os.environ:
            os.environ[key] = value.strip().strip("'").strip('"')


def _cfg() -> tuple[str, str]:
    _load_env_file(Path.home() / ".config" / "orca-bridge" / "agent.env")
    base = (os.environ.get("ORCA_BRIDGE_URL") or "").rstrip("/")
    token = (os.environ.get("ORCA_BRIDGE_AGENT_TOKEN") or "").strip()
    if not base or not token:
        raise SystemExit("set ORCA_BRIDGE_URL and ORCA_BRIDGE_AGENT_TOKEN")
    return base, token


def _request(url: str, token: str, payload: dict | None, timeout: int) -> tuple[int, object]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "orca-bridge-relay/0.2",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if resp.status == 204 or not raw:
                return resp.status, None
            return resp.status, json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        return exc.code, body
    except Exception as exc:  # noqa: BLE001
        return 0, str(exc)


def _heartbeat(status: int | None, extra: str = "") -> None:
    path = Path.home() / ".config" / "orca-bridge" / "relay.heartbeat"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "pid": os.getpid(),
        "generation": int(os.environ.get("ORCA_BRIDGE_GENERATION") or "0"),
        "ts": time.time(),
        "status": status,
        "note": extra,
    }
    tmp = path.with_suffix(".heartbeat.tmp")
    tmp.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    tmp.replace(path)


def main() -> int:
    base, token = _cfg()
    generation = os.environ.get("ORCA_BRIDGE_GENERATION") or "0"
    sys.stderr.write(f"orca-bridge relay -> {base} gen={generation} pid={os.getpid()}\n")
    _heartbeat(None, "starting")
    failures = 0
    while True:
        _heartbeat(None, "poll")
        status, body = _request(f"{base}/agent/poll", token, {}, timeout=30)
        _heartbeat(status, "polled")
        if status == 204 or body is None:
            failures = 0
            continue
        if status != 200 or not isinstance(body, dict) or not body.get("id"):
            sys.stderr.write(f"poll {status}: {body}\n")
            failures += 1
            time.sleep(min(2.0, 0.4 * failures))
            continue
        failures = 0
        result = call_tool(str(body.get("name") or ""), body.get("arguments") or {})
        put_status, put_body = _request(
            f"{base}/agent/result",
            token,
            {
                "id": body["id"],
                "content": result.get("content"),
                "isError": result.get("isError", False),
            },
            timeout=15,
        )
        _heartbeat(put_status, "result")
        if put_status != 200:
            sys.stderr.write(f"result {put_status}: {put_body}\n")
            time.sleep(1)


if __name__ == "__main__":
    raise SystemExit(main())
