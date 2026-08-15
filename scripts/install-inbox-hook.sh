#!/bin/sh
# Inbox files stay on disk as an unused leftover. Do not wrap Orca's official
# agent-hooks — pane done/working comes from `orca worktree ps` / orca_ps.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
conf="${HOME}/.config/orca-bridge"
user_grok="${HOME}/.grok/hooks/orca-inbox.json"
grok_official="${HOME}/.orca/agent-hooks/grok-hook.sh"
codex_official="${HOME}/.orca/agent-hooks/codex-hook.sh"

mkdir -p "$conf"
printf '%s\n' "$root" >"${conf}/root"
chmod 600 "${conf}/root"

unwrap_official() {
  target=$1
  if [ ! -f "$target" ] || [ ! -w "$target" ]; then
    return 0
  fi
  if ! grep -q "orca-bridge-inbox begin" "$target"; then
    return 0
  fi
  /usr/bin/python3 - "$target" <<'PY'
import pathlib
import re
import sys

path = pathlib.Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
text = re.sub(
    r"# --- orca-bridge-inbox begin ---\n.*?# --- orca-bridge-inbox end ---\n",
    "",
    text,
    count=1,
    flags=re.S,
)
path.write_text(text, encoding="utf-8")
PY
}

unwrap_official "$grok_official"
unwrap_official "$codex_official"
rm -f "$user_grok"

echo "official hook wraps removed"
echo "  $grok_official"
echo "  $codex_official"
echo "status source is orca_ps (orca worktree ps), not per-agent hooks"
