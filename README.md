# orca-bridge

中文 | [English](README.en.md)

从聊天里开 [Orca](https://onorca.dev)。人在 Hermes / OpenClaw / Grok Bot 里说话，agent 先调 `orca_ps` 看每扇窗是 `working` / `done` / `interrupted`，再 `orca_read` 看当前尾巴。状态来自 `orca worktree ps`，不是 per-agent hook，也不要去包 `~/.orca/agent-hooks`。

产品面是 [Agent Plugins 1.0.0](https://github.com/agentplugins/agent-plugins-spec) 包（`plugin.json` + `skills/` + `mcp.json`）+ stdio MCP（`python3 bin/orca-mcp.py`）。Orca.app 必须和这些本地工具跑在同一台 Mac 上。

![本仓库 stdio MCP，xfce4-terminal 实拍：对 `python3 bin/orca-mcp.py` 先 `initialize`，再 `tools/list`。活工具名：`orca_ps`、`orca_read`、`orca_send`、`orca_inbox`、`orca_gate_list`。不是 Markdown 表的截图，也不是 Orca.app / Hermes 窗口。](docs/screenshots/tools-list.png)

![同一条终端。第一帧已经是终端（没有黑场），然后 `initialize` → `tools/list`。](docs/screenshots/tools-list.gif)

## 聊天里先看窗

1. 说了项目名：`orca_ps` 带 `query`。没说：空参 `orca_ps`。
2. 进度看返回里的 `state` / `interrupted` / `lastAssistantMessage`。要活尾巴再 `orca_read`（默认 200 行；不带 cursor 就是当前尾巴）。这是屏幕缓冲，不是全文 transcript。
3. 要往窗里写信：先 `orca_terminals` 再 `orca_send`。先确认。
4. 卡门：`orca_gate_list`。没有绑定的 Run 就空列表 + 一句说明。`orca_gate_resolve` 也要先确认。

其余：`orca_worker_read` 只给有 orchestration `dispatch` id 的窗；手动 Grok / Codex 窗用 `orca_read`。`orca_inbox` 是可选的拉取文件，窗做没做完仍看 `orca_ps`。

## 窗状态（`orca_ps`）

`orca_ps` 就是 `orca worktree ps` 的快照。要拍到真窗，本机得有 Orca.app 和 `orca` CLI。

**`orca-ps.png`：待补 / not captured。** 写这份 README 的机器是 Linux，没有 Orca。没有用假的 pane 列表顶替。

```text
$ uname -a
Linux cursor 6.12.94+ #1 SMP PREEMPT_DYNAMIC Thu Aug 20 16:06:39 UTC 2026 x86_64

$ orca worktree ps
bash: orca: command not found

$ # 同一条 stdio MCP：tools/call orca_ps
orca executable not found: orca
```

有 Mac、Orca.app 开着、`orca worktree ps` 能列出至少一扇带 `state` 的窗时，再补这张。

## 装到哪个聊天

密钥只写 `~/.config/orca-bridge/`（权限 `600`），不要进 git，不要打进 README。

### Hermes Agent（同一台 Mac）

这版 Hermes 吃的是原生 `plugin.yaml`，不是这份可移植的 `plugin.json` 包。用 MCP：

```bash
hermes mcp add orca-bridge \
  --command python3 \
  --args "$PWD/bin/orca-mcp.py"

hermes mcp test orca-bridge
```

新开一轮 Hermes，试：`帮我看一下 xxx 项目进度`。

### OpenClaw（同一台 Mac）

```bash
openclaw plugins install .
openclaw plugins inspect orca-bridge
openclaw gateway restart
```

新一点的 OpenClaw 会认这个 Agent Plugins 包（skill + stdio MCP）。没有公网 URL。

### Grok Bot（云）

Grok Bot 的工具在云 Linux 上，摸不到你 Mac 上的 `orca`。要自己有一条 HTTPS Worker。免费 Cloudflare 账号即可，**不要用别人的地址**。带 `/t/<token>/mcp` 的整行 URL 是钥匙：只公开域名，漏了就轮换 Worker secret。

人在浏览器注册并 `wrangler login`；其余交给本机 Agent。步骤和可复制提示词：[docs/grok-bot-setup.md](docs/grok-bot-setup.md)。

完成通知（窗做完 / 卡门 / 失败）是本机门铃，**不改**这条 HTTPS MCP。Grok Bot 没有入站 webhook，敲门走 Cursor 账号已有的事件监听：**Linear 或 Slack，只选一个**。

```bash
scripts/setup-notify.sh
```

![`scripts/setup-notify.sh` 向导第一屏：Linear 或 Slack，只选一个。这是终端向导，不是 Slack / Linear 网页。](docs/screenshots/setup-notify.png)

默认 Linear（短 issue 进 team 里的 `bot-inbox` 项目，标题 `[orca] 项目 · done|gate|fail`）。那是门铃箱，不是开发板。Slack 是备选。信箱继续拉。怎么挂监听：[docs/grok-bot-notify.md](docs/grok-bot-notify.md)。

## 规矩

- 状态看 `orca_ps`，不要改 `~/.orca/agent-hooks`。
- Grok Bot 门铃是 Linear **或** Slack，不要两个都配。信箱继续拉（`orca_inbox`）。
- Mac relay 重载用 `scripts/reload-mac-relay.sh`（先起新进程再切）。
- 密钥只放 `~/.config/orca-bridge/`，不要进 git。

## 目录

```text
plugin.json                 Agent Plugins 清单
mcp.json                    stdio → ./bin/orca-mcp.py
bin/orca-mcp.py             stdio MCP（换行 JSON + Content-Length）
bin/orca_bridge.py          共用工具
bin/orca-relay-supervise.py Mac 出站 relay
bin/orca_notify.py          Grok Bot 门铃（Linear 或 Slack）
relay/                      Grok Bot 可选的 Cloudflare Worker
scripts/setup-notify.sh     新人：只选一个通知通道
skills/orca-bridge/SKILL.md
docs/screenshots/           README 用的实拍（见该目录说明）
```
