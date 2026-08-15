#!/usr/bin/env python3
"""Keep the Mac relay child alive and hot-swap it on SIGHUP.

launchd owns this process. Reload starts a new child, waits for its
heartbeat, then stops the old one — never an empty poller window.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

CONF = Path.home() / ".config" / "orca-bridge"
HEARTBEAT = CONF / "relay.heartbeat"
STATE = CONF / "relay.supervise.json"
CHILD = Path(__file__).resolve().parent / "orca-relay-agent.py"
READY_WAIT_SEC = 12.0


def _write_state(payload: dict) -> None:
    CONF.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp.replace(STATE)


def _heartbeat() -> dict:
    if not HEARTBEAT.is_file():
        return {}
    try:
        data = json.loads(HEARTBEAT.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _child_ready(proc: subprocess.Popen, generation: int, started: float) -> bool:
    if proc.poll() is not None:
        return False
    beat = _heartbeat()
    if int(beat.get("pid") or 0) != proc.pid:
        return False
    if int(beat.get("generation") or 0) != generation:
        return False
    if str(beat.get("note") or "") not in {"poll", "polled", "result"}:
        return False
    ts = float(beat.get("ts") or 0)
    return ts >= started - 1


def _spawn(generation: int) -> subprocess.Popen:
    env = os.environ.copy()
    env["ORCA_BRIDGE_GENERATION"] = str(generation)
    return subprocess.Popen(
        [sys.executable, str(CHILD)],
        cwd=str(CHILD.parent.parent),
        env=env,
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def _stop(proc: subprocess.Popen | None, timeout: float = 5.0) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.send_signal(signal.SIGTERM)
    deadline = time.time() + timeout
    while time.time() < deadline and proc.poll() is None:
        time.sleep(0.1)
    if proc.poll() is None:
        proc.kill()
        proc.wait(timeout=2)


class Supervisor:
    def __init__(self) -> None:
        self.generation = 1
        self.child: subprocess.Popen | None = None
        self.reload_requested = False
        self.stop_requested = False

    def _handle_hup(self, _signum: int, _frame: object) -> None:
        self.reload_requested = True

    def _handle_stop(self, _signum: int, _frame: object) -> None:
        self.stop_requested = True

    def _record(self) -> None:
        _write_state(
            {
                "supervisor_pid": os.getpid(),
                "child_pid": None if self.child is None else self.child.pid,
                "generation": self.generation,
                "ts": time.time(),
            }
        )

    def start_initial(self) -> None:
        self.child = _spawn(self.generation)
        self._record()
        sys.stderr.write(f"relay supervise start pid={self.child.pid} gen={self.generation}\n")

    def hot_swap(self) -> None:
        if self.child is None:
            self.start_initial()
            return
        nxt = self.generation + 1
        started = time.time()
        new_child = _spawn(nxt)
        sys.stderr.write(f"relay hot-swap start pid={new_child.pid} gen={nxt}\n")
        deadline = started + READY_WAIT_SEC
        while time.time() < deadline:
            if self.stop_requested:
                _stop(new_child)
                return
            if _child_ready(new_child, nxt, started):
                old = self.child
                self.child = new_child
                self.generation = nxt
                self._record()
                _stop(old)
                sys.stderr.write(f"relay hot-swap cutover gen={nxt}\n")
                return
            if new_child.poll() is not None:
                sys.stderr.write(f"relay hot-swap child died rc={new_child.returncode}\n")
                return
            time.sleep(0.15)
        sys.stderr.write("relay hot-swap aborted: new child never heartbeated; keeping old\n")
        _stop(new_child)

    def run(self) -> int:
        signal.signal(signal.SIGHUP, self._handle_hup)
        signal.signal(signal.SIGTERM, self._handle_stop)
        signal.signal(signal.SIGINT, self._handle_stop)
        self.start_initial()
        while not self.stop_requested:
            if self.reload_requested:
                self.reload_requested = False
                self.hot_swap()
            if self.child is not None and self.child.poll() is not None:
                if self.stop_requested:
                    break
                sys.stderr.write(
                    f"relay child exit rc={self.child.returncode}; respawn gen={self.generation}\n"
                )
                time.sleep(0.4)
                self.child = _spawn(self.generation)
                self._record()
            time.sleep(0.2)
        _stop(self.child)
        return 0


if __name__ == "__main__":
    raise SystemExit(Supervisor().run())
