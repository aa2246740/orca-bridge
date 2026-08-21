# orca-bridge

[中文](README.md) | English

Steer [Orca](https://onorca.dev) from a chat agent (Hermes / OpenClaw / Grok Bot). From chat, call `orca_ps` to see each pane `working` / `done` / `interrupted`, then `orca_read` for the live tail. Status is `orca worktree ps`, not a per-agent hook. Do not wrap `~/.orca/agent-hooks`.

The product surface is an [Agent Plugins 1.0.0](https://github.com/agentplugins/agent-plugins-spec) pack (`plugin.json` + `skills/` + `mcp.json`) plus the stdio MCP (`python3 bin/orca-mcp.py`). Orca.app must be running on the same Mac as the local tools.

![This repo's stdio MCP, shot in xfce4-terminal: `initialize` then `tools/list` against `python3 bin/orca-mcp.py`. Live names: `orca_ps`, `orca_read`, `orca_send`, `orca_inbox`, `orca_gate_list`. Not a screenshot of a Markdown table, and not an Orca.app / Hermes window.](docs/screenshots/tools-list.png)

![The same terminal. Frame 0 is already the terminal (no black lead-in), then `initialize` → `tools/list`.](docs/screenshots/tools-list.gif)

## From chat

1. Named project: `orca_ps` with `query`. Otherwise `orca_ps` with no args.
2. Progress is `state` / `interrupted` / `lastAssistantMessage` on that snapshot. For the live tail, `orca_read` (default 200 lines; omit `cursor` for the current tail). Screen buffer, not a full transcript.
3. To type into a pane: `orca_terminals`, then `orca_send`. Confirm first.
4. Gates: `orca_gate_list`. No bound Run → empty list plus a note. `orca_gate_resolve` also waits for a yes.

Also: `orca_worker_read` only with a live orchestration `dispatch` id. Manual Grok / Codex panes use `orca_read`. `orca_inbox` is an optional leftover pull file; done/working is still `orca_ps`.

## Pane status (`orca_ps`)

`orca_ps` is a snapshot of `orca worktree ps`. A live pane shot needs Orca.app and the `orca` CLI on the same machine.

**`orca-ps.png`: 待补 / not captured.** This README was written on Linux. There is no Orca here. No mock pane list.

```text
$ uname -a
Linux cursor 6.12.94+ #1 SMP PREEMPT_DYNAMIC Thu Aug 20 16:06:39 UTC 2026 x86_64

$ orca worktree ps
bash: orca: command not found

$ # same stdio MCP: tools/call orca_ps
orca executable not found: orca
```

Capture this slot on a Mac where Orca.app is open and `orca worktree ps` lists at least one pane with a real `state`.

## Install

Secrets stay in `~/.config/orca-bridge/` (mode `600`). Not in git. Not in this README.

### Hermes Agent (same Mac)

This Hermes release loads native plugins (`plugin.yaml`), not the portable `plugin.json` pack. Use MCP:

```bash
hermes mcp add orca-bridge \
  --command python3 \
  --args "$PWD/bin/orca-mcp.py"

hermes mcp test orca-bridge
```

Start a new Hermes session. Try: `帮我看一下 xxx 项目进度`.

### OpenClaw (same Mac)

```bash
openclaw plugins install .
openclaw plugins inspect orca-bridge
openclaw gateway restart
```

Newer OpenClaw maps this Agent Plugins bundle (skill + stdio MCP). No public URL.

### Grok Bot (cloud)

Grok Bot's tools run on cloud Linux. They cannot see `orca` on your Mac, so you need your own HTTPS Worker. A free Cloudflare account is enough. **Do not use someone else's URL.** The full line with `/t/<token>/mcp` is the key: publish the hostname only. If it leaks, rotate the Worker secret.

You sign up in the browser and run `wrangler login`. A local agent can do the rest. Steps and a copy-paste prompt: [docs/grok-bot-setup.md](docs/grok-bot-setup.md).

Done / gate / fail notify is a local doorbell. It does **not** change the HTTPS MCP. Grok Bot has no inbound webhook, so the knock uses a Cursor-account listener you already have: **Linear or Slack, one channel**.

```bash
scripts/setup-notify.sh
```

![First screen of `scripts/setup-notify.sh`: Linear or Slack, pick one. Terminal wizard, not a Slack / Linear web UI.](docs/screenshots/setup-notify.png)

Default is Linear (a short issue in the team's `bot-inbox` project, title `[orca] project · done|gate|fail`). That project is a doorbell box, not a board. Slack is the fallback. Inbox stays pull. How to hang the listener: [docs/grok-bot-notify.md](docs/grok-bot-notify.md).

## Rules

- Status is `orca_ps`. Do not edit `~/.orca/agent-hooks`.
- Grok Bot doorbell is Linear **or** Slack, not both. Inbox stays pull (`orca_inbox`).
- Reload the Mac relay with `scripts/reload-mac-relay.sh` (new process up first).
- Secrets stay in `~/.config/orca-bridge/`, never in git.

## Layout

```text
plugin.json                 Agent Plugins manifest
mcp.json                    stdio → ./bin/orca-mcp.py
bin/orca-mcp.py             stdio MCP (newline JSON + Content-Length)
bin/orca_bridge.py          shared tools
bin/orca-relay-supervise.py Mac outbound relay
bin/orca_notify.py          Grok Bot doorbell (Linear or Slack)
relay/                      optional Cloudflare Worker for Grok Bot
scripts/setup-notify.sh     newcomer: pick one notify channel
skills/orca-bridge/SKILL.md
docs/screenshots/           README shots (see the note in that folder)
```
