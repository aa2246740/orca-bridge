#!/bin/sh
# KeepAlive launchd supervisor: pull MCP jobs from the Worker and run local orca.
# Reload is a hot-swap: new child heartbeats, then the old child is stopped.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
conf="${HOME}/.config/orca-bridge"
plist="${HOME}/Library/LaunchAgents/dev.orca.orca-bridge-relay.plist"
label="dev.orca.orca-bridge-relay"
uid=$(id -u)
target="gui/${uid}/${label}"

if [ ! -f "$conf/agent.env" ]; then
  echo "missing $conf/agent.env (ORCA_BRIDGE_URL + ORCA_BRIDGE_AGENT_TOKEN)" >&2
  exit 2
fi
chmod 600 "$conf/agent.env"
mkdir -p "$conf" "${HOME}/Library/LaunchAgents"

write_plist() {
  cat >"$plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>${label}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>${root}/bin/orca-relay-supervise.py</string>
  </array>
  <key>WorkingDirectory</key><string>${root}</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>${conf}/relay.log</string>
  <key>StandardErrorPath</key><string>${conf}/relay.err</string>
</dict>
</plist>
EOF
}

start_spare() {
  # Hold the Worker poller open while launchd is rewritten.
  /usr/bin/python3 "${root}/bin/orca-relay-agent.py" >>"${conf}/relay.log" 2>>"${conf}/relay.err" &
  echo $!
}

wait_heartbeat() {
  pid=$1
  gen=${2:-0}
  deadline=$(( $(date +%s) + 12 ))
  while [ "$(date +%s)" -lt "$deadline" ]; do
    if [ -f "${conf}/relay.heartbeat" ]; then
      if /usr/bin/python3 - "$pid" "$gen" "${conf}/relay.heartbeat" <<'PY'
import json, sys, time
pid, gen, path = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
try:
    data = json.loads(open(path, encoding="utf-8").read())
except Exception:
    raise SystemExit(1)
if int(data.get("pid") or 0) != pid:
    raise SystemExit(1)
if gen and int(data.get("generation") or 0) not in (0, gen):
    raise SystemExit(1)
if str(data.get("note") or "") not in {"poll", "polled", "result"}:
    raise SystemExit(1)
if time.time() - float(data.get("ts") or 0) > 15:
    raise SystemExit(1)
raise SystemExit(0)
PY
      then
        return 0
      fi
    fi
    sleep 0.15
  done
  return 1
}

loaded=0
if launchctl print "$target" >/dev/null 2>&1; then
  loaded=1
fi

# If the supervisor is already what launchd runs, just SIGHUP it.
if [ "$loaded" -eq 1 ]; then
  current=$(launchctl print "$target" 2>/dev/null | awk '/orca-relay-supervise.py/ { print "supervisor"; exit } /orca-relay-agent.py/ { print "agent"; exit }')
  if [ "$current" = "supervisor" ]; then
    exec "$root/scripts/reload-mac-relay.sh"
  fi
fi

spare=""
spare=$(start_spare)
if ! wait_heartbeat "$spare" 0; then
  echo "spare relay did not heartbeat; aborting so the old poller stays up" >&2
  kill "$spare" 2>/dev/null || true
  exit 3
fi

write_plist
if [ "$loaded" -eq 1 ]; then
  launchctl bootout "$target" 2>/dev/null || true
fi
launchctl bootstrap "gui/${uid}" "$plist"
launchctl enable "$target"

deadline=$(( $(date +%s) + 15 ))
sup_ok=0
while [ "$(date +%s)" -lt "$deadline" ]; do
  if launchctl print "$target" >/dev/null 2>&1; then
    child=$(/usr/bin/python3 - "${conf}/relay.supervise.json" <<'PY'
import json, sys, pathlib
p = pathlib.Path(sys.argv[1])
if not p.is_file():
    raise SystemExit(1)
data = json.loads(p.read_text(encoding="utf-8"))
pid = data.get("child_pid")
if not pid:
    raise SystemExit(1)
print(pid)
PY
    ) || child=""
    if [ -n "${child:-}" ] && wait_heartbeat "$child" 0; then
      sup_ok=1
      break
    fi
  fi
  sleep 0.2
done

if [ "$sup_ok" -ne 1 ]; then
  echo "supervisor did not come up; leaving spare pid=$spare running" >&2
  exit 4
fi

kill "$spare" 2>/dev/null || true
echo "relay supervisor loaded (hot cutover; spare $spare stopped)"
