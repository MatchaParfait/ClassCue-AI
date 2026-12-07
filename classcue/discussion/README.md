# 课堂片段分享

用户在桌面应用或本机网页版的复习页圈选视频区间，预览两端的字幕和可见的精选 PPT。勾选需要的图片后复制讲解指令，再粘贴到配置了片段 MCP 的 Agent 聊天中。 [复习页入口](../../frontend/src/components/VideoClipDiscussion.tsx) · [使用与连接说明](../../integrations/agent/docs/clip-discussion.md)

| 文件 | 负责什么 |
| --- | --- |
| [clip_preview.py](clip_preview.py) | 校验视频选区，查找相交的字幕和区间内可见的精选 PPT，生成预览资料指纹。 |
| [clip_share.py](clip_share.py) | 保存片段 ID、字幕授权范围、资料版本及所选图片。校验资料版本并分批返回授权内容。 |
| [shared.py](shared.py) | 提供片段业务错误类型和用于保存记录与计算指纹的稳定 JSON 编码。 |

复习页通过片段路由预览并创建分享。Agent 通过独立 MCP 的 `read_clip` 读取已分享片段，本机连接验证调用与当前视频库。 [片段路由](../../api/clip_discussion.py) · [stdio 入口](../../integrations/agent/server.mjs) · [本机连接](../course_mcp/connection.py)

例如分享 `05:30–06:20` 时，首次读取先返回选中的 PPT，再返回原视频时间轴上的字幕。后续调用可读取授权范围内的上下文。如果重新转写或提取 PPT 后资料版本已变化，用户需要重新预览并复制指令。 [预览边界](../../tests/test_clip_preview.py) · [授权、资料变更与续读](../../tests/test_clip_discussion.py) · [宿主图文顺序](../../tests/test_clip_mcp_hosts.py)
