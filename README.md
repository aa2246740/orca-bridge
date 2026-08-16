# orca-bridge

Steer [Orca](https://onorca.dev) from a chat agent. Pane `working` / `done` / `interrupted` comes from `orca worktree ps` (`orca_ps`). Do not wrap `~/.orca/agent-hooks`.

This repo is an [Agent Plugins 1.0.0](https://github.com/agentplugins/agent-plugins-spec) package: `plugin.json` + `skills/` + `mcp.json` (stdio → `./bin/orca-mcp.py`). Orca.app must be running on the same Mac as the local tools.

## Tools

| Tool | Notes |
| --- | --- |
| `orca_ps` | Snapshot: `state` / `interrupted` / `lastAssistantMessage`. Optional `query` / `state` |
| `orca_terminals` | Live handles for one worktree; re-list before send |
| `orca_read` | Screen buffer. No cursor = current tail. Not a full transcript |
| `orca_send` | Paste, then submit. Confirm first |
| `orca_worker_read` | Dispatch only. Manual panes use `orca_read` |
| `orca_inbox` | Leftover pull file. Status is `orca_ps` |
| `orca_gate_list` / `orca_gate_resolve` | Gates. No bound Run → empty list + note |

## Install

Pick the agent that talks to Orca.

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

Grok Bot 的工具在云 Linux 上，必须自己有一条 HTTPS Worker。免费 Cloudflare 账号即可，**不要用别人的地址**。

人在浏览器注册并 `wrangler login`；其余交给本机 Agent。完整步骤和可复制提示词：[docs/grok-bot-setup.md](docs/grok-bot-setup.md)。

带 `/t/<token>/mcp` 的整行 URL 是钥匙。只公开域名。漏了就轮换 Worker secret。

完成通知（窗做完 / 卡门 / 失败）是本机门铃，**不改**这条 HTTPS MCP。Grok Bot 没有入站 webhook，所以敲门走 Cursor 账号已有的事件监听：**Linear 或 Slack，只选一个**。向导：

```bash
scripts/setup-notify.sh
```

默认走 Linear（短 issue 进 team 里的 `bot-inbox` 项目，标题 `[orca] 项目 · done|gate|fail`）。那是门铃箱，不是开发板。Slack 是备选。信箱继续拉。怎么挂监听：[docs/grok-bot-notify.md](docs/grok-bot-notify.md)。

## Rules

- Status is `orca_ps`, not per-agent hooks. Do not edit `~/.orca/agent-hooks`.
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
```
