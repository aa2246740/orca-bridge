#!/usr/bin/env python3
"""launchd entry: poll Orca panes and knock Linear or Slack."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from orca_notify import watch_loop  # noqa: E402


if __name__ == "__main__":
    once = "--once" in sys.argv
    raise SystemExit(watch_loop(once=once))
