# 用 Agent 讲解课堂片段

在 ClassCue 复习页圈选一段视频，把生成的讲解指令发给 Codex 或 DeepSeek Harness。Agent 会读取该段字幕和你选中的 PPT，可以按原视频时间引用老师的讲解。

## 首次连接

先启动 ClassCue 一次，并安装可在 PowerShell 中调用的 [Node.js](https://nodejs.org/en/download) 24 或更新版本。在 ClassCue **安装目录**（便携版为解压目录）打开 PowerShell，按所用客户端生成并添加配置。这份配置可以用于之后分享的片段。

### Codex

```powershell
.\integrations\agent\connect.ps1
```

将输出的 `[mcp_servers.classcue_clip]` 配置块加入当前 Codex 配置 `config.toml`（用户配置通常在 `~/.codex/config.toml`），保留其他配置，再重启 Codex。

### DeepSeek Harness

```powershell
.\integrations\agent\connect.ps1 -Client DeepSeek
```

将输出的 YAML 列表项加入桌面配置 `profiles/desktop/cordis.patch.yml`。默认配置目录为 `~/.dsh/`，设置了 `DSH_HOME` 时使用该目录。保留其他补丁条目，完全退出 DeepSeek Harness 后重新打开。

这两条命令配置的片段 MCP 只提供 `read_clip`。要连课程 MCP，在对应命令后加上 `-Scope Courses`，将生成的课程配置作为独立条目加入客户端。课程连接成功后，可以问「用 ClassCue 课程 MCP 列出我视频库里的课程」。

## 试一次

1. 在桌面应用或本机网页版打开一个已有字幕的视频，点击视频下方书签旁的「讲解片段」，拖动进度条上的手柄圈出老师正在讲解的一段。
2. 点击「预览片段」。预览显示选区两端的教师原话及可选的 PPT。按需勾选图片，然后点击「复制讲解指令」。
3. 把指令粘贴到已连接的客户端，可以接着问「老师在这段里得出了什么结论？请标出对应的原视频时间。」

连接正常时，Agent 会调用 `read_clip`，按原视频时间读取字幕和所选 PPT。需要补充上下文时，可以读同一视频选区前后各两分钟以内的字幕，范围在视频起点和终点自动截断。材料较长时可分页读取。若重转写或重提取 PPT 后提示原材料已变化，请重新复制指令。

可以把 `integrations/agent/skills/classcue-clip/` 复制到客户端能够发现的 Skill 目录。Codex 和 DeepSeek Harness 默认都扫描用户的 `~/.agents/skills/`。只连接 MCP 也能运行复习页复制的指令。

发送指令后，客户端会处理读取到的课堂材料，字幕和图片可能进入客户端所用的模型服务。
