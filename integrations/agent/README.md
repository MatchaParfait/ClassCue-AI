# ClassCue 本机 MCP

`connect.ps1` 为 Codex 或 DeepSeek Harness 生成配置。`server.mjs` 在 `--clips` 模式下提供 `read_clip`，在 `--courses` 下提供课程检索和处理工具。`course-tools.mjs` 定义课程工具并调用本机 Python 入口。`build.mjs` 生成随应用分发的 bundle，`skills/` 提供对应的学习指引。

[转写初始化 Skill](skills/classcue-setup/SKILL.md) 使用同一个课程 MCP 连接。首次初始化或调整模型时使用，日常学习仍沿用课程 Skill。

例如在 ClassCue 框选 `05:30–06:20`，复制指令并粘贴到具有片段连接的客户端，即可按原视频时间读取所选 PPT 和字幕。参见[连接说明](../../docs/features/clip-discussion-mcp.md)、[协议测试](test/package.test.mjs)和[宿主验收](../../tests/test_clip_mcp_hosts.py)。
