# Grok Bot 完成通知：Slack 或 Linear，只选一个

Grok Bot **没有入站 webhook**（Cursor 论坛 2026-08-12，官方还在跟）。能叫醒一个**已经存在**的 Grok Bot 对话的，只有：

- 你自己在对话里说话
- 定时 routine
- Cursor 账号集成事件：Slack / GitHub / Linear / Teams / Sentry / PagerDuty

GitHub 监听没有「普通 issue 创建 / 评论」，**不要当铃**。

本机信箱 `~/.config/orca-bridge/inbox.jsonl` 继续写，Grok Bot 继续用 `orca_inbox` **拉**。Linear / Slack 只负责敲门。

不要两个都配。这个 plugin 自己的 Grok Bot 路径默认走 **Linear**。

---

## 新人怎么走

人在终端跑（或让本机 Agent 代跑，但选频道、贴 webhook 这两步得你自己定）：

```bash
scripts/setup-notify.sh
```

向导会：

1. 讲清楚 Grok Bot 为什么需要门铃、信箱为什么还是拉的
2. 让你 **1 Linear / 2 Slack / 3 关** 三选一，不会逼你配第二个
3. 选 Linear 时必须落到一个 **inbox 项目**（默认名 `bot-inbox`）。这是门铃箱，不是开发板。没有就打开 Linear 让你建，建完再写配置。门铃票不会进 team 根，也不会进 slides 之类的正经项目
4. 按你的选择写 `~/.config/orca-bridge/notify.json`（权限 600）
5. 可选装 launchd：`dev.orca.orca-bridge-notify`（和 HTTPS relay 是兄弟进程，不改 Worker）
6. 可选发一条测试敲门

已经配过、只想换频道：再跑一遍向导即可，`channel` 始终只有一个。

只装 watcher、配置已经写好：

```bash
scripts/install-notify-watch.sh
python3 bin/orca_notify.py status
```

本机自检：

```bash
python3 bin/orca_notify.py self-test
python3 bin/orca_notify.py tick --dry-run
```

第一次真实 `tick` 只拍基线：当前已经 `done` 的窗不会补敲。之后每一次 **working / interrupted → done / fail** 都再敲；同一轮不连敲。去重键是 `kind:paneKey:c{轮次}:{stateStartedAt|updatedAt}`，不是 paneKey 一辈子一次。新的 pending gate 另敲。

不要改 `~/.orca/agent-hooks`。状态来源是 `orca worktree ps`，不是 per-agent Stop hook。

---

## Linear 通知长什么样

标题（Grok Bot 用这个过滤）：

```text
[orca] <项目名> · done
[orca] <项目名> · gate
[orca] <orca-bridge> · fail
[orca] orca-bridge · test
```

`done` = 窗从 working 变为完成；`gate` = 新的决策卡门；`fail` = 窗中断 / 失败。测试敲门是 `test`。

只建在指定 team 的 **inbox 项目**（默认 `bot-inbox`），状态 **Backlog**，优先级 **low**。不进 team 根，不进别的项目。正文只有一句「这是门铃，去拉 orca_ps / orca_inbox」，加上 pane / paneKey。**不要把这张 Linear 当开发工单，也不要把 `bot-inbox` 当开发板。**

本机用已连接的 Orca Linear：

```bash
orca linear create --title "[orca] demo · done" --team <KEY> --project bot-inbox --state Backlog --priority low --body-file - --json
```

---

## 你要在 Grok Bot 里挂哪一种监听

### 选 Linear（默认）

Cursor **账号集成**里的 Linear，不是再装一个 Linear plugin。

挂这一条：

- 来源：**Linear**
- 事件：**Issue created**（新 issue / issue created）
- 范围：向导里那个 team（票只会出现在 `bot-inbox`）
- 过滤：标题以 `[orca]` 开头

不要挂：Issue updated、Comment created、status changed、cycle 结束。我们只**新建**一张短 issue，不改旧票、不评论。

醒了之后：对标题里的项目名调 `orca_ps`，必要时 `orca_inbox`。不要实现那张 Linear。

### 选 Slack

Cursor **账号集成**里的 Slack，不是 Grok-for-Slack 应用。

1. 单独开一个频道（例如 `#orca-knocks`）
2. 给这个频道建 [Incoming Webhook](https://api.slack.com/messaging/webhooks)，把 URL 交给向导
3. Grok Bot 挂：**该频道的新消息**，过滤文本以 `[orca]` 开头

不要挂「每个新消息」到忙碌频道。SpaceXAI 也不建议这种宽监听。

---

## 本机文件

| 路径 | 作用 |
| --- | --- |
| `~/.config/orca-bridge/notify.json` | `channel` 为 `linear` / `slack` / `off`，只生效一个 |
| `~/.config/orca-bridge/notify.state.json` | 基线 + 已敲门指纹，避免重复敲 |
| `~/.config/orca-bridge/notify.heartbeat` | launchd 探活 |
| `~/.config/orca-bridge/inbox.jsonl` | 继续给 `orca_inbox` 拉 |

仓库里的 `notify.example.json` 只是形状，不要把 webhook 或别人的 team 提交进 git。
