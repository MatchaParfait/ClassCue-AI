# ClassCue 本机 MCP

在 Codex 或 DeepSeek Harness 中查找自己的课堂讲解、阅读字幕和 PPT，或让 Agent 解释你在 ClassCue 里圈选的一段视频。MCP 随 ClassCue Windows 应用分发，按用途选择连接。

- **课程 MCP**可以列出课程和视频，按字幕、书签等查找讲解，并按需读取 PPT 或视频画面，也可以管理转写和批处理任务。
- **片段 MCP**读取你在复习页分享的字幕和所选 PPT，适合已经知道要问哪一段时使用。

## 快速连接 Codex

1. 按 [ClassCue 下载与安装](../../README.md#下载与安装)获取 Windows 应用，安装后启动一次。另需安装 [Node.js](https://nodejs.org/en/download) 24 或更新版本，并确保 PowerShell 中能运行 `node --version`。
2. 在 ClassCue **安装目录**（便携版为解压目录）打开 PowerShell，运行以下命令生成课程 MCP 配置。

   ```powershell
   .\integrations\agent\connect.ps1 -Scope Courses
   ```

3. 将输出的 `[mcp_servers.classcue_courses]` 配置块加入 Codex 的 `config.toml`（用户配置通常在 `~/.codex/config.toml`），保留其他配置，然后重启 Codex。

## 试一次

在 Codex 的新聊天发送：

> 用 ClassCue 课程 MCP 列出我视频库里的课程。库为空时请直接告诉我。

连接正常时，Codex 会调用 `list_courses`，列出课程，或报告库为空。试这一步无需先转写视频。

## 继续使用

- 课程连接使用 `-Scope Courses`。见 [DeepSeek Harness 连接步骤](docs/clip-discussion.md#deepseek-harness)。
- 可以直接用复习页复制的指令提问。见[片段 MCP 连接与试用](docs/clip-discussion.md)。
- 课程 MCP 可搭配内置 Skill 使用。见[课程工具用法](docs/course-tools.md#使用)、[课程学习 Skill](skills/classcue-courses/SKILL.md)和[转写初始化 Skill](skills/classcue-setup/SKILL.md)。

交给 MCP 的课堂材料会进入当前对话，可能由客户端配置的模型服务处理。

开发者可查阅[工具参考与维护命令](docs/course-tools-reference.md)、[协议测试](test/package.test.mjs)和[宿主验收](../../tests/test_clip_mcp_hosts.py)。
