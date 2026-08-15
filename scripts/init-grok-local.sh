#!/bin/sh
# Write Mac-side tokens and env for the Grok Bot path.
# Usage: scripts/init-grok-local.sh https://your-worker.your-subdomain.workers.dev
set -eu

base=${1:-}
if [ -z "$base" ]; then
  echo "usage: $0 https://<worker>.<subdomain>.workers.dev" >&2
  exit 2
fi
case "$base" in
  https://*) ;;
  *)
    echo "base URL must start with https://" >&2
    exit 2
    ;;
esac
base=${base%/}

conf="${HOME}/.config/orca-bridge"
mkdir -p "$conf"
chmod 700 "$conf"

if [ ! -f "$conf/mcp.token" ]; then
  python3 -c 'import secrets; print(secrets.token_urlsafe(32), end="")' >"$conf/mcp.token"
fi
if [ ! -f "$conf/agent.token" ]; then
  python3 -c 'import secrets; print(secrets.token_urlsafe(32), end="")' >"$conf/agent.token"
fi
chmod 600 "$conf/mcp.token" "$conf/agent.token"

mcp=$(cat "$conf/mcp.token")
agent=$(cat "$conf/agent.token")

printf 'ORCA_BRIDGE_URL=%s\nORCA_BRIDGE_AGENT_TOKEN=%s\n' "$base" "$agent" >"$conf/agent.env"
chmod 600 "$conf/agent.env"

printf '%s/t/%s/mcp\n' "$base" "$mcp" >"$conf/edith-url.txt"
chmod 600 "$conf/edith-url.txt"

echo "wrote $conf/agent.env and $conf/edith-url.txt"
echo "put these Worker secrets (values stay in those files, do not paste into chat):"
echo "  MCP_TOKEN     <- $conf/mcp.token"
echo "  AGENT_TOKEN   <- $conf/agent.token"
echo "Grok Bot Add MCP URL is in $conf/edith-url.txt"
