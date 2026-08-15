#!/usr/bin/env python3
"""Sidecar for Grok/Codex Stop: write ~/.config/orca-bridge/inbox.jsonl.

Does not replace ~/.orca/agent-hooks/*. Official hooks still POST to Orca.
This script only appends an unread inbox row so EDITH can pull orca_inbox.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from orca_bridge import inbox_from_hook, write_last_conclusion  # noqa: E402


def _read_payload() -> dict | None:
    raw = sys.stdin.read()
    if not raw.strip():
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def main() -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--land", action="store_true")
    parser.add_argument("--title", default="")
    parser.add_argument("--summary", default="")
    parser.add_argument("--worktree", default="")
    parser.add_argument("--terminal", default="")
    args, _unknown = parser.parse_known_args()

    if args.land:
        summary = args.summary.strip() or sys.stdin.read().strip()
        if not summary:
            return 0
        write_last_conclusion(
            summary,
            title=args.title or os.environ.get("ORCA_INBOX_TITLE") or "done",
            worktree=args.worktree or os.environ.get("ORCA_WORKTREE_ID") or "",
            terminal=args.terminal or os.environ.get("ORCA_PANE_KEY") or "",
        )
        return 0

    inbox_from_hook(_read_payload())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
