# 视频库检索

这里一起维护字幕原文查询、同音匹配、语义索引和视频库统一搜索。原文搜索服务桌面和网页的字幕弹窗。统一搜索服务课程 MCP，也为独立网页的语义搜索提供候选。模型和索引由课程检索设置与课程工具共用。

| 文件 | 负责什么 |
| --- | --- |
| [literal.py](literal.py) | 按原文查询字幕，生成匹配高亮、视频计数和分页结果。 |
| [phonetics.py](phonetics.py) | 按需建立发音索引，补充同音候选并保留原文证据。 |
| [unified.py](unified.py) | 汇总视频目录、书签、字幕和已保存分析，组装片段证据，返回覆盖情况和分页快照。 |
| [semantic.py](semantic.py) | 按相似度召回字幕片段，按字幕身份回读原句，并合并字面与语义排名。 |
| [semantic_index.py](semantic_index.py) | 切分字幕、建立向量索引，计算覆盖，随原文变化使旧索引失效。 |
| [embedding_runtime.py](embedding_runtime.py) | 准备模型权重和 CPU 或 GPU 环境，管理推理子进程及查询向量缓存。 |
| [embedding_worker.py](embedding_worker.py) | 在独立环境内执行本地推理，经标准输入输出交换 JSON 消息。 |
| [\_\_init\_\_.py](__init__.py) | 声明业务包。调用方从对应模块导入所需入口。 |

桌面与网页的原文搜索由 HTTP 路由转交给 `VideoStore.search_subtitles()`，再调用 `literal.py`。统一搜索由 `CourseTools.search_library()` 核对视频库和课程范围后调用 `unified.py`。同音与语义检索的细节由统一搜索调度。桌面设置通过语义路由管理模型和索引，课程 MCP 通过课程工具提交准备与建索引任务。 [视频库](../video_store.py) · [原文搜索路由](../../api/main.py) · [课程工具](../course_mcp/tools.py) · [语义路由](../../api/semantic_search.py)

### 业务用例

**按原话找讲解。** 在桌面 App 的文件夹里搜「分治」，结果涵盖该文件夹及所有子文件夹，可继续加载和跳转到原视频。 [原文范围与分页测试](../../tests/test_subtitle_search.py) · [弹窗交互测试](../../frontend/src/components/GlobalSearch.test.tsx)

**记得大意时核对原话。** 在 Codex 里询问老师怎样用规范化减少重复存储。课程工具可组合关键词和语义候选，随后按混合结果的回读范围核对原字幕。原句修改后，系统不沿用旧语义索引。 [语义证据和索引回归](../../tests/test_semantic_search.py) · [统一搜索与分页测试](../../tests/test_library_search.py)

**准备语义检索。** 选择设备和课程后可准备模型并为已有字幕建索引。推理进程由 `embedding_runtime.py` 通过 `python -m classcue.library_search.embedding_worker` 启动。 [模型准备测试](../../tests/test_semantic_runtime.py) · [子进程协议测试](../../tests/test_semantic_worker.py) · [发行清单](../../release_manifest.toml)
