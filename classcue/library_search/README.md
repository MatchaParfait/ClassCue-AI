# 视频库检索

桌面和网页字幕弹窗走 [literal.py](literal.py)。它按原文查全库、当前视频或递归的文件夹范围，保存原句和开始时间，不修改字幕。

课程 MCP 走 [unified.py](unified.py)，在同一读取快照里搜索目录、书签、字幕和已保存考点。查找结果带证据、上下文区间和回看链接。Agent 扩展候选关键词不需要本地模型。[phonetics.py](phonetics.py) 提供按需构建的轻量同音索引；同音候选不能代替核对原句。

可选的向量检索自本次版本移除。[retired_vectors.py](retired_vectors.py) 仅支持旧任务的安全退役和受确认的旧资源清理，不创建、下载或推理模型。参见[旧版升级和清理](../../docs/retired-vector-search.md)。
