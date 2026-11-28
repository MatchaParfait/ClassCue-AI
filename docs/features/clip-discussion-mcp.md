# 用 Agent 讲解课堂片段

在视频复习页选择「讲解片段」，用进度条调整范围，打开「预览片段」。预览只显示选区两端的教师原话和可选 PPT。勾选需要的图片，点击「复制讲解指令」，在 Codex 或 DeepSeek Harness 对话中粘贴并发送。可以在指令末尾补充自己的疑问。

Agent 可以按需补读同一视频中选区前后各两分钟内的字幕，遇到视频开头或结尾会自动缩短范围。复制出的文本含片段 ID 和工具名。首次读取按原视频时间提供选中 PPT 和字幕，大段材料可续读。重新转写或提取 PPT 后，若原分享的资料版本有变化，请重新复制指令。

## 首次连接

首次使用时，在所用客户端添加 ClassCue 的本机片段读取工具。添加后，客户端便能根据指令里的片段 ID 调用 ClassCue。每次分享都可以沿用这份配置。

在 ClassCue 安装目录执行下方命令生成配置，需要已启动过一次 ClassCue，并安装可从终端调用的 Node.js 24 或更新版本。脚本在终端输出配置。

```powershell
.\integrations\agent\connect.ps1
.\integrations\agent\connect.ps1 -Client DeepSeek
```

- Codex 使用第一条命令，将输出添加到当前 Codex 配置 `config.toml`。保留原有配置项，重启客户端后使用。
- DeepSeek Harness 使用第二条命令，将输出的 YAML 列表项加入其桌面配置 `profiles/desktop/cordis.patch.yml`，通常位于 `~/.dsh/` 下。有自定义 `DSH_HOME` 时使用该目录。保留已有补丁条目，完全退出客户端后重新打开。
- 将 `integrations/agent/skills/classcue-clip/` 复制到相应客户端能发现的 Skill 目录。Codex 和 DeepSeek Harness 默认都扫描用户的 `~/.agents/skills/`。仅配置 MCP 时，复制指令依然包含可执行的读取步骤。

配置片段连接时仅开放 `read_clip`。需要原有课程检索、全片字幕和处理任务时，另用 `-Scope Courses` 生成独立的课程配置。已经配置过独立 MCP 的用户用上述脚本重新生成配置，更新客户端的启动路径。只使用旧 ClassCue 桌面桥接插件的用户可以在客户端卸载该插件。

已退役从 ClassCue 打开或准备 Codex、DSH 原生讨论的入口。旧会话在对应客户端的历史中查看。工作区快照和旧绑定记录仍保留。字幕和图片由所连接的 Agent 客户端处理，发送后可能进入当前模型服务。

旧便携版内置的更新器可能拒绝新 MCP 路径。遇到该情况，从新目录启动新版，原安装及原数据目录留作备份。
