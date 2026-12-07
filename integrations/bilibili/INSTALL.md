# B 站浏览助手安装与使用

首次安装请按[快速安装](README.md#快速安装)操作。

## 安装说明

- 解压后保留完整目录。在能看到 `integrations` 的仓库根目录运行命令，Codex 会从 `.agents/plugins/marketplace.json` 找到插件。安装脚本首次运行需要联网下载 Python 依赖。
- 已从当前目录注册 `classcue` 市场时，可以跳过 `codex plugin marketplace add .`。如果市场来源是 GitHub，请使用包含该插件的仓库版本准备运行环境，再刷新已有市场并安装。
- 如果以前手工配置过 `[mcp_servers.bilibili]`，启用插件前先停用该入口，避免重复连接。

## 第一次使用

在 Codex 的新聊天里附上题图，或粘贴题干，发送：

> 帮我在 B 站找这道题的讲解。请给我视频、分 P、可以跳转的时间，以及它和原题哪里相似。

也可以用 `$bilibili-question-search` 指定[按题找讲解 Skill](skills/bilibili-question-search/SKILL.md)。Codex 读取题图并提炼搜索词，B 站接收的是搜索词。找到能核实的例题后，Codex 会给出分 P 和讲解时间。若关键条件只出现在画面上、暂时没有足够证据，结果会标明待核实的部分。

还可以试试这些用法：

| 想做什么 | 可以这样问 |
| --- | --- |
| 用字幕定位讲解 | 搜 Python 入门，列出 5 个视频及作者和链接。选一个查看分 P，有字幕就引用时间链接总结。 |
| 按分区和时长筛选 | 从 B 站人工智能区前 3 页找 10 到 20 分钟、10 万到 100 万播放的视频，告诉我查了多少候选。 |
| 在浏览器里观看 | 刷一页 B 站热门，挑 3 个科技视频，给出链接并打开第一个。 |

组合筛选只覆盖已读取的列表。字幕缺失时，Codex 会说明情况。

## 扫码登录与本机数据

需要登录时，可以说「我要登录 B 站，请显示扫码二维码，等我确认后再读取字幕」。二维码需要支持显示图片的客户端，使用 B 站手机 App 扫码确认，有效期为 180 秒。默认浏览器使用自己的登录状态。

运行环境、缓存和插件的登录状态默认保存在 `~/.codex/local-mcp/bilibili`，与 ClassCue 应用的课程库和登录状态分开。插件用 Windows DPAPI 保存当前用户的登录凭据。搜索词和字幕可能保存在本机缓存中。取回的字幕会进入当前 Codex 聊天及其使用的模型服务。

如果要把插件数据放到其他位置，可设置 `BILIBILI_MCP_HOME` 为独立的绝对路径。安装脚本和启动 Codex 的进程需要读到相同的设置。若插件报告平台暂停，先检查 B 站和账号状态，再明确要求恢复。重新登录不会解除暂停。

## 卸载

先退出 Codex 和手工启动的 B 站 MCP 会话。在源码仓库根目录运行以下命令，
由脚本移除 `bilibili@classcue` 并清理本机 Python 环境和临时二维码。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\integrations\bilibili\scripts\uninstall.ps1
```

- 已在 Codex 移除插件时，加 `-LocalOnly` 只清理本机文件。
- 默认保留可供重新安装后复用的扫码登录和 SQLite 缓存。要清除它们，加 `-PurgeData`。
- 要先查看将执行的操作，加 `-WhatIf`。实际安装使用了 `BILIBILI_MCP_HOME` 时，
  卸载前设置同一个目录。旧版自定义目录可以先运行新版 `setup.ps1 -AdoptLegacyRuntime`
  登记已有环境，确认该目录供这个插件专用后再执行卸载。
- 文件被占用时，脚本会提示关闭对应会话后重试。安装脚本不写入 pip 下载缓存。

[返回插件首页](README.md)
