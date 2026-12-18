# ClassCue-AI 0.4.0

这版统一了视频库、搜索、处理、复习和设置页的界面。字幕处理页重新编排了转写和 AI 分析的进度与证据；首页仍可在 2D 和 3D 奶蛙之间切换。

## 课程检索和升级

- **新版不再使用向量检索。** 网页和桌面仍可查找字幕原文并按时间戳回看。课程 MCP 仍支持关键词、组合词和同音候选检索，也能回读上下文核对原文。
- **旧 MCP 调用需要迁移。** `semantic_query` 参数和 `get_semantic_status`、`start_semantic_prepare`、`start_semantic_setup`、`start_semantic_index` 已移除。请更新旧脚本；升级后重新连接 ClassCue MCP，或重启客户端来加载新版工具列表。
- **升级不会自动删除旧资源。** 如需检查残留，请打开「设置 → 存储与导入 → 旧课程检索缓存」。旧模型和运行环境只显示路径，不会移动或删除；只有你明确确认后，应用才会移除当前课程库内可识别的旧向量索引。视频、字幕、考点、书签和进度都不在清理范围。见[旧向量检索缓存说明](https://github.com/MatchaParfait/ClassCue-AI/blob/a6deec6c8855aff0147b3da1dc2be9146d58d9b1/docs/retired-vector-search.md)。

## 下载

Windows 10/11 x64 用户推荐下载 `ClassCue-AI-0.4.0-Windows-x64-Setup.exe`。便携版用户可下载 `ClassroomVideoStudy-0.4.0-windows-x64.zip`，完整解压到独立目录后启动。首次启动需要联网准备运行依赖，字幕模型按需下载。
