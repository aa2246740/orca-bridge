#!/bin/sh
# launchd sibling of the HTTPS relay. Polls orca worktree ps; knocks Linear or Slack.
# Does not wrap ~/.orca/agent-hooks. Does not touch the Worker.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
conf="${HOME}/.config/orca-bridge"
plist="${HOME}/Library/LaunchAgents/dev.orca.orca-bridge-notify.plist"
label="dev.orca.orca-bridge-notify"
uid=$(id -u)
target="gui/${uid}/${label}"

if [ ! -f "$conf/notify.json" ]; then
  echo "missing $conf/notify.json — run scripts/setup-notify.sh first" >&2
  exit 2
fi

chmod 600 "$conf/notify.json"
mkdir -p "$conf" "${HOME}/Library/LaunchAgents"

cat >"$plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>${label}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>${root}/bin/orca-notify-watch.py</string>
  </array>
  <key>WorkingDirectory</key><string>${root}</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>${conf}/notify.log</string>
  <key>StandardErrorPath</key><string>${conf}/notify.err</string>
</dict>
</plist>
EOF

if launchctl print "$target" >/dev/null 2>&1; then
  launchctl bootout "$target" 2>/dev/null || true
  sleep 0.4
fi
if ! launchctl bootstrap "gui/${uid}" "$plist"; then
  sleep 0.6
  launchctl bootstrap "gui/${uid}" "$plist"
fi
launchctl enable "$target"

deadline=$(( $(date +%s) + 12 ))
ok=0
while [ "$(date +%s)" -lt "$deadline" ]; do
  if [ -f "${conf}/notify.heartbeat" ]; then
    if /usr/bin/python3 - "${conf}/notify.heartbeat" <<'PY'
import json, sys, time
path = sys.argv[1]
try:
    data = json.loads(open(path, encoding="utf-8").read())
except Exception:
    raise SystemExit(1)
if time.time() - float(data.get("ts") or 0) > 20:
    raise SystemExit(1)
if str(data.get("note") or "") not in {"tick", "ps-error", "error"}:
    raise SystemExit(1)
raise SystemExit(0)
PY
    then
      ok=1
      break
    fi
  fi
  sleep 0.2
done

if [ "$ok" -ne 1 ]; then
  echo "notify watcher did not heartbeat; see $conf/notify.err" >&2
  exit 3
fi

echo "notify watcher loaded ($label)"
/usr/bin/python3 "$root/bin/orca_notify.py" status
