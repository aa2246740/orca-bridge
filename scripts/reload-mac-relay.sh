#!/bin/sh
# Hot-swap the Mac relay child. Never kickstart -k (that opens an empty window).
set -eu
conf="${HOME}/.config/orca-bridge"
label="dev.orca.orca-bridge-relay"
uid=$(id -u)
target="gui/${uid}/${label}"
state="${conf}/relay.supervise.json"

if ! launchctl print "$target" >/dev/null 2>&1; then
  echo "relay launchd job is not loaded; run scripts/install-mac-relay.sh" >&2
  exit 2
fi

if ! launchctl print "$target" 2>/dev/null | grep -q orca-relay-supervise.py; then
  echo "relay is still the old single process; installing supervisor via hot cutover" >&2
  exec "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)/install-mac-relay.sh"
fi

old_pid=""
old_gen=""
if [ -f "$state" ]; then
  old_pid=$(/usr/bin/python3 -c "import json; d=json.load(open('${state}')); print(d.get('child_pid') or '')")
  old_gen=$(/usr/bin/python3 -c "import json; d=json.load(open('${state}')); print(d.get('generation') or '')")
fi

launchctl kill HUP "$target"

deadline=$(( $(date +%s) + 15 ))
while [ "$(date +%s)" -lt "$deadline" ]; do
  if [ -f "$state" ] && [ -f "${conf}/relay.heartbeat" ]; then
    if /usr/bin/python3 - "$state" "${conf}/relay.heartbeat" "${old_pid:-}" "${old_gen:-}" <<'PY'
import json, sys, time
state, beat_path, old_pid, old_gen = sys.argv[1:5]
try:
    st = json.loads(open(state, encoding="utf-8").read())
    beat = json.loads(open(beat_path, encoding="utf-8").read())
except Exception:
    raise SystemExit(1)
child = str(st.get("child_pid") or "")
gen = str(st.get("generation") or "")
if not child or child == str(old_pid or ""):
    raise SystemExit(1)
if old_gen and gen == str(old_gen):
    raise SystemExit(1)
if str(beat.get("pid") or "") != child:
    raise SystemExit(1)
if str(beat.get("note") or "") not in {"poll", "polled", "result"}:
    raise SystemExit(1)
if time.time() - float(beat.get("ts") or 0) > 15:
    raise SystemExit(1)
raise SystemExit(0)
PY
    then
      echo "relay hot-swapped"
      exit 0
    fi
  fi
  sleep 0.15
done

echo "relay reload did not confirm a new heartbeat; old child should still be up" >&2
exit 3
