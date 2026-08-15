#!/bin/sh
# Run the Grok Bot-facing Streamable HTTP MCP on localhost.
# Grok Bot cannot see the local stdio plugin. It needs this URL (via HTTPS tunnel).
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
export ORCA_BRIDGE_HOST="${ORCA_BRIDGE_HOST:-127.0.0.1}"
export ORCA_BRIDGE_PORT="${ORCA_BRIDGE_PORT:-8765}"
if [ -z "${ORCA_BRIDGE_TOKEN:-}" ]; then
  echo "Set ORCA_BRIDGE_TOKEN first (long random string)." >&2
  exit 2
fi
exec python3 "$root/bin/orca-mcp-http.py"
