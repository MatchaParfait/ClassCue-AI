# 课堂片段分享

`clip_preview.py` 预览选区内已有字幕与可见的精选 PPT。`clip_share.py` 记录片段 ID、授权范围和资料版本，处理图文读取及分页。外部入口由[片段路由](../../api/clip_discussion.py)和独立 MCP 的 `read_clip` 提供。

例如分享 `05:30–06:20` 时，首次读取先返回选中的 PPT，再返回原视频时间轴上的字幕。后续调用可读取授权范围内的上下文。详见[片段回归](../../tests/test_clip_discussion.py)。
