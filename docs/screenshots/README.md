# screenshots

README 用的产品面是 CLI / MCP，和 [dshx](https://github.com/why913/dshx) 一样：真终端，不是 Orca.app / Hermes / OpenClaw / Grok Bot 的壳。

| 文件 | 来源 |
| --- | --- |
| `tools-list.png` | 本机 `xfce4-terminal`，对这仓库的 `python3 bin/orca-mcp.py` 先 `initialize` 再 `tools/list` |
| `tools-list.gif` | 同一窗口。第一帧已经是终端，没有黑场，然后 `initialize` → `tools/list` |
| `setup-notify.png` | 本机 `xfce4-terminal` 跑 `scripts/setup-notify.sh` 的向导第一屏（Linear / Slack / Off） |
| `orca-ps.png` | **未拍 / not captured。** 这台 Linux 没有 `orca`。不要用假的 pane 列表顶替 |

`orca-ps` 拍不了时的原样错误：

```text
$ orca worktree ps
bash: orca: command not found

$ # tools/call orca_ps via python3 bin/orca-mcp.py
orca executable not found: orca
```

机器：`Linux cursor 6.12.94+`，`x86_64`。窗口装饰是这台 VM 上的 XFCE，不是 macOS，也不是 Orca.app。
