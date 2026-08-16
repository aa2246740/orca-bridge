#!/bin/sh
# Newcomer doorbell: Slack or Linear, never both. Grok Bot has no inbound webhook.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
conf="${HOME}/.config/orca-bridge"
py="${root}/bin/orca_notify.py"
mkdir -p "$conf"
chmod 700 "$conf"

say() { printf '%s\n' "$*"; }
ask() {
  prompt=$1
  def=${2:-}
  if [ -n "$def" ]; then
    printf '%s [%s]: ' "$prompt" "$def" >&2
  else
    printf '%s: ' "$prompt" >&2
  fi
  IFS= read -r ans || ans=""
  if [ -z "$ans" ]; then
    printf '%s' "$def"
  else
    printf '%s' "$ans"
  fi
}

say ""
say "orca-bridge notify — one doorbell for Grok Bot"
say "Grok Bot cannot receive a webhook from this Mac (Cursor forum, 2026-08-12)."
say "What wakes an existing Grok Bot chat: you talking, a scheduled routine,"
say "or Cursor-account events: Slack / Linear / Teams / Sentry / PagerDuty."
say "GitHub has no normal issue-created listener, so it is not a bell."
say ""
say "Inbox stays a pull file (orca_inbox). This step only knocks."
say "Pick exactly one channel. Do not configure both."
say ""
say "  1) Linear  — create a short issue. Hang Grok Bot Linear: Issue created."
say "               Default for this plugin's own Grok Bot path."
say "  2) Slack   — post to a channel via incoming webhook."
say "               Hang Grok Bot Slack: new message in that channel (narrow filter)."
say "  3) Off     — write inbox only, no doorbell."
say ""

channel=""
while [ -z "$channel" ]; do
  choice=$(ask "Choose 1 / 2 / 3" "1")
  case "$choice" in
    1|linear|Linear|L) channel=linear ;;
    2|slack|Slack|S) channel=slack ;;
    3|off|Off|o) channel=off ;;
    *) say "Type 1, 2, or 3." ;;
  esac
done

if [ "$channel" = "off" ]; then
  /usr/bin/python3 "$py" write-config --channel off
  say "Notify off. orca_inbox still works if you write it; Grok Bot will not be woken."
  exit 0
fi

if [ "$channel" = "linear" ]; then
  say ""
  say "Linear path"
  say "1. In Orca, connect Linear (same account Grok Bot will listen to)."
  say "2. Issues go into a dedicated inbox project (default name: bot-inbox)."
  say "   That project is a doorbell box, not a development board."
  say "   Knocks never land on the team root or on a real product project."
  say "3. This Mac creates a short issue there when a pane finishes, a gate"
  say "   appears, or a pane fails. If bot-inbox is missing, the wizard asks"
  say "   you to create it (Orca cannot create Linear projects)."
  say "4. In Grok Bot: Cursor account integration → Linear → Issue created"
  say "   (new issue). Scope it to the team you pick below."
  say "   Filter: title starts with [orca]"
  say "   Do not hang Issue updated, Comment created, or status changed."
  say "   When it wakes: orca_ps + orca_inbox. The Linear ticket is not the work."
  say ""
  if ! /usr/bin/python3 "$py" teams | grep -q '"key"'; then
    say "No Linear teams from \`orca linear team list\`. Connect Linear in Orca, then re-run."
    exit 2
  fi
  say "Connected teams:"
  /usr/bin/python3 - "$py" <<'PY'
import json, subprocess, sys
raw = subprocess.check_output([sys.executable, sys.argv[1], "teams"], text=True)
teams = json.loads(raw)
for i, team in enumerate(teams, 1):
    ws = (team.get("workspace") or {}).get("name") or ""
    print(f"  {i}) {team.get('key')}  {team.get('name')}  ({ws})")
PY
  pick=$(ask "Team number or key" "1")
  eval "$(/usr/bin/python3 - "$py" "$pick" <<'PY'
import json, subprocess, sys
raw = subprocess.check_output([sys.executable, sys.argv[1], "teams"], text=True)
teams = json.loads(raw)
pick = sys.argv[2].strip()
chosen = None
if pick.isdigit():
    idx = int(pick) - 1
    if 0 <= idx < len(teams):
        chosen = teams[idx]
else:
    for team in teams:
        if team.get("key") == pick or team.get("id") == pick or team.get("name") == pick:
            chosen = team
            break
if not chosen:
    raise SystemExit("no such team")
ws = (chosen.get("workspace") or {}).get("id") or ""
def sh(name, value):
    print(f"{name}='{str(value).replace(chr(39), chr(39)+chr(92)+chr(39)+chr(39))}'")
sh("TEAM_KEY", chosen.get("key") or "")
sh("TEAM_ID", chosen.get("id") or "")
sh("TEAM_WS", ws)
PY
)"
  inbox_name=$(ask "Inbox Linear project name" "bot-inbox")
  say ""
  say "Resolving inbox project '$inbox_name' (doorbell box, not a board)…"
  while true; do
    if /usr/bin/python3 "$py" ensure-inbox \
      --name "$inbox_name" \
      --team "$TEAM_KEY" \
      --team-id "$TEAM_ID" \
      --workspace "$TEAM_WS" >"${conf}/ensure-inbox.json"
    then
      break
    fi
    open_url=$(/usr/bin/python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("openUrl") or "")' "${conf}/ensure-inbox.json")
    say ""
    say "No Linear project named $inbox_name on team $TEAM_KEY."
    say "Create it now. Name it exactly: $inbox_name"
    say "This is a doorbell box, not a development board. Do not use slides or any product project."
    if [ -n "$open_url" ]; then
      say "Open: $open_url"
      say "Click New project → name $inbox_name → Create project."
    fi
    ask "Press Enter after the project exists (or Ctrl-C to abort)" "" >/dev/null
  done
  eval "$(/usr/bin/python3 - "${conf}/ensure-inbox.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
proj = data.get("project") or {}
def sh(name, value):
    print(f"{name}='{str(value).replace(chr(39), chr(39)+chr(92)+chr(39)+chr(39))}'")
sh("PROJECT_NAME", proj.get("name") or "")
sh("PROJECT_ID", proj.get("id") or "")
sh("PROJECT_URL", proj.get("url") or "")
PY
)"
  rm -f "${conf}/ensure-inbox.json"
  if [ -z "${PROJECT_ID:-}" ]; then
    say "Could not read inbox project id."
    exit 2
  fi
  /usr/bin/python3 "$py" write-config \
    --channel linear \
    --team "$TEAM_KEY" \
    --team-id "$TEAM_ID" \
    --workspace "$TEAM_WS" \
    --project "$PROJECT_NAME" \
    --project-id "$PROJECT_ID" \
    --state Backlog \
    --priority low
  say "Linear doorbell: team $TEAM_KEY / project $PROJECT_NAME"
  if [ -n "${PROJECT_URL:-}" ]; then
    say "  $PROJECT_URL"
  fi
  say "Inbox still pull. Do not file real work in $PROJECT_NAME."
fi

if [ "$channel" = "slack" ]; then
  say ""
  say "Slack path"
  say "This is the Cursor-account Slack integration Grok Bot already listens to,"
  say "not a Grok-for-Slack app install."
  say ""
  say "1. Slack → the channel Grok Bot should hear (a dedicated #orca-knocks is best)."
  say "2. Create an Incoming Webhook for that same channel:"
  say "   https://api.slack.com/messaging/webhooks"
  say "3. In Grok Bot: Cursor account integration → Slack → new message"
  say "   in that channel only. Filter: text starts with [orca]"
  say "   Do not hang “every new message” on a busy channel."
  say "4. When it wakes: orca_ps + orca_inbox."
  say ""
  webhook=$(ask "Incoming webhook URL")
  slack_ch=$(ask "Channel name (for the Grok Bot filter reminder)" "orca-knocks")
  /usr/bin/python3 "$py" write-config \
    --channel slack \
    --webhook "$webhook" \
    --slack-channel "$slack_ch"
  say "Slack doorbell: #$slack_ch. Inbox still pull."
fi

say ""
install=$(ask "Install launchd watcher now? [Y/n]" "Y")
case "$install" in
  n|N|no|No) say "Config saved. Later: $root/scripts/install-notify-watch.sh" ;;
  *) "$root/scripts/install-notify-watch.sh" ;;
esac

say ""
testk=$(ask "Send a one-shot test knock now? [y/N]" "N")
case "$testk" in
  y|Y|yes|Yes)
    /usr/bin/python3 "$py" knock-test --kind test
    say "If Grok Bot is already listening, it should wake and pull orca_ps / orca_inbox."
    ;;
esac

say ""
say "Done. Re-run this script to switch Linear ↔ Slack (still only one)."
say "Docs: docs/grok-bot-notify.md"
if [ "$channel" = "linear" ]; then
  say "Grok Bot listener: Linear → Issue created → team ${TEAM_KEY:-<your team>} / project ${PROJECT_NAME:-bot-inbox} → title starts with [orca]"
elif [ "$channel" = "slack" ]; then
  say "Grok Bot listener: Slack → new message in #${slack_ch:-channel} → text starts with [orca]"
fi
