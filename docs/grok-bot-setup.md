# Grok Bot：用免费 Cloudflare 自己搭一条桥

Grok Bot 的工具跑在它的云 Linux 上，摸不到你 Mac 上的 `orca`。所以要有一段 **公网 HTTPS**：Grok Bot 把活丢上去，你这台 Mac 的 relay **出站拉走**再跑 `orca`。

这段公网用 **Cloudflare Workers 免费档** 就够。不要用别人的 Worker 地址，那是别人电脑的钥匙。

你要准备：

- 一台装着 [Orca](https://onorca.dev) 的 Mac（Orca.app 开着）
- 一个邮箱（注册 Cloudflare）
- 本机有 `git`、`python3`、`node`（18+，用来跑 `npx wrangler`）
- Grok Bot 账号

没有自己的域名也可以先走 `*.workers.dev`。若 Mac relay 报 `1010` / Access denied，再把一个你自己的域名加进 Cloudflare（免费套餐即可）。

---

## 人自己做的两步（浏览器）

Agent 登不了你的邮箱，这两步只能你点。

### 1. 注册 Cloudflare（免费）

1. 打开 [https://dash.cloudflare.com/sign-up](https://dash.cloudflare.com/sign-up)
2. 用邮箱 + 密码，或 Google / GitHub
3. 点邮件里的验证链接
4. 计划选 **Free**
5. 若向导让你「添加网站 / Add a site」：**可以跳过**。左侧进 **Workers & Pages** 即可，不必先买域名

注册完你就有一个免费账号，能部署 Worker。

### 2. 让本机 `wrangler` 登录这个账号

在终端（或让 Agent 跑这一条，然后你在弹出的浏览器里点允许）：

```bash
cd relay
npx wrangler login
```

浏览器出现 Cloudflare 授权页，用刚注册的账号同意。终端里 `npx wrangler whoami` 能看到邮箱，这一步才算完。

---

## 其余交给本机 Agent

把下面「给 Agent 的提示词」整段复制给这台 Mac 上的编程 Agent（Hermes / Cursor / 任意能跑终端的）。它会：改 Worker 配置、部署、生成本机 token、装 launchd relay，最后给你一行要粘进 Grok Bot 的 URL。

**不要**让 Agent 把 token 打在聊天里。它应只写 `~/.config/orca-bridge/`（权限 `600`），你自己 `cat` 那一行去 Grok Bot。

### 给 Agent 的提示词

````text
请按仓库 docs/grok-bot-setup.md 把 orca-bridge 的 Grok Bot 路径装到这台 Mac。

硬性规则：
- 不要用别人的 Worker 地址。每人自己 deploy 一条。
- 不要把 MCP_TOKEN、AGENT_TOKEN、edith-url.txt 的内容写进聊天、README 或 git。
- 密钥只写 ~/.config/orca-bridge/，chmod 600。
- 不要改 ~/.orca/agent-hooks。
- 只 deploy 从 wrangler.example.jsonc 复制出来的本机 wrangler.jsonc（workers_dev true，不要 routes，不要填别人的域名）。

步骤：
1. 确认本机有 python3、node（18+）、git；Orca.app 能跑；`orca worktree ps` 有输出。
2. 克隆 https://github.com/aa2246740/orca-bridge（若当前目录已经是这个仓库就用当前目录）。
3. 在 relay/ 用 wrangler.example.jsonc 覆盖成本机 wrangler.jsonc：workers_dev true，不要 routes。把 name 改成全球不撞车的，例如 orca-bridge-<用户名缩写>。
4. 若 wrangler 未登录：跑 `npx wrangler login`，停下来让我在浏览器点允许，然后 `npx wrangler whoami` 确认。
5. `cd relay && npx wrangler deploy`。记下打印出来的 https://<name>.<subdomain>.workers.dev（这是 origin，不要带 /mcp）。
6. 在仓库根执行：`scripts/init-grok-local.sh https://<name>.<subdomain>.workers.dev`（不要覆盖已有 token，除非我明确说轮换）。
7. 把密钥灌进 Worker（从文件读，不要 echo 到命令行历史）：
     cd relay
     npx wrangler secret put MCP_TOKEN < ~/.config/orca-bridge/mcp.token
     npx wrangler secret put AGENT_TOKEN < ~/.config/orca-bridge/agent.token
8. `scripts/install-mac-relay.sh`。用 `launchctl print gui/$(id -u)/dev.orca.orca-bridge-relay` 确认 running；~/.config/orca-bridge/relay.heartbeat 在 20 秒内更新。
9. 验收（把 URL 读进变量，不要打印）：
     URL=$(cat ~/.config/orca-bridge/edith-url.txt)
     curl -sS -A 'Mozilla/5.0' -o /tmp/orca-bridge-init.json -w '%{http_code}\n' -X POST "$URL" \
       -H 'content-type: application/json' \
       -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"setup","version":"0"}}}'
   应为 200，body 里 serverInfo.name 是 orca-bridge。
   再对同一 URL 调 tools/call orca_ps。若 Mac relay 日志出现 1010，告诉我需要自己的域名绑到这个 Worker；不要改用别人的域名。
10. 告诉我：Worker 的 origin（不含 token）、Grok Bot 要填的文件路径（~/.config/orca-bridge/edith-url.txt）、以及「打开 Grok Bot → Add MCP server → 把该文件整行贴成 URL」。
11. 完成通知（门铃，不改 Worker）：跑 `scripts/setup-notify.sh`。
    Slack 和 Linear 只选一个，不要两个都配。这个 plugin 的 Grok Bot 路径默认 Linear。
    选 Linear 时必须落到 inbox 项目（默认名 bot-inbox，没有就建）。
    那是门铃箱，不是开发板；不要把票丢在 team 根上。
    向导写 ~/.config/orca-bridge/notify.json 并装 launchd
    `dev.orca.orca-bridge-notify`。不要改 ~/.orca/agent-hooks。
    对照 docs/grok-bot-notify.md：Linear 挂 Issue created；
    Slack 挂指定频道的新消息。过滤标题/正文以 `[orca]` 开头。

做完停。我自己去 Grok Bot 粘贴 MCP URL，挂上选中的 Linear/Slack 监听，并说「帮我看一下 xxx 项目进度」做最终验收。
````

---

## 你自己贴进 Grok Bot

1. 打开 Grok Bot
2. Add MCP server（不要填 `command`，只要 URL）
3. 本机执行 `cat ~/.config/orca-bridge/edith-url.txt`，把**整行**贴进去  
   形如：`https://你的worker.你的子域.workers.dev/t/<一长串>/mcp`
4. 新开对话，说：`帮我看一下 xxx 项目进度`

这一整行就是钥匙。不要截图发群，不要进 git。域名可以公开，带 `/t/…` 的那行不行。

怀疑漏了：再跑一遍 `init-grok-local.sh` 前先删掉 `~/.config/orca-bridge/*.token`，重新 `wrangler secret put`，Grok Bot 里改成新 URL。旧地址立刻失效。

---

## 本机常驻

- MCP relay：`scripts/install-mac-relay.sh` / `scripts/reload-mac-relay.sh`（先起新进程再切）
- 完成门铃：`scripts/setup-notify.sh`（Linear 或 Slack 二选一，见 [grok-bot-notify.md](grok-bot-notify.md)）
- Orca.app 必须开着

---

## 可选：自己有域名

`*.workers.dev` 被拦（1010）时：

1. Cloudflare 控制台把域名加进来（免费，改 NS）
2. Worker 设置里把该主机名绑到这个 Worker
3. `init-grok-local.sh https://你的域名` 再装一次 relay
4. Grok Bot 改用新 URL
