# 讨论

`classcue/discussion/` 保存桌面讨论共用的编码、错误类型和单题来源读取。Codex 和 DSH 各自管理桌面连接、工作区与讨论绑定。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 提供 `study_snapshot()`，在准备单题讨论时加载单题来源适配。 |
| `question_source.py` | 读取已保存的资料题或视频题图。首次准备生成快照，续开既有讨论只核对题目版本。 |
| `shared.py` | 提供 `BridgeFailure`，供 HTTP 路由读取错误码。`encode()` 保留 Unicode、字段顺序和紧凑格式，供 SQLite 绑定和片段指纹使用。 |

视频片段从 `POST /api/codex-bridge/video-clips/preview` 预览所选字幕和 PPT，再通过 `POST /api/codex-bridge/video-clips` 准备草稿。`CodexBridge` 使用字幕、精选 PPT 和课程归属生成快照及讨论 ID，历史和原讨论可从视频页再次打开。片段流程可在 DSH 与单题来源模块不可用时独立运行。参见[片段快照实现](../codex_video_clip.py)、[Codex HTTP 路由](../../api/codex_bridge.py)和[隔离回归](../../tests/test_codex_video_clip.py)。

打开已保存的单题时，`CodexBridge.prepare()` 和 `DshBridge.prepare()` 共用单题入口。比如一份包含正文和原图的资料题，首次准备会保留用户所选文字与裁剪图的次序。再次准备时按当前题目版本找到旧讨论，版本改变时需要明确新建。参见[Codex 桥接](../codex_bridge.py)、[DSH 桥接](../dsh_bridge.py)、[单题回归](../../tests/test_study_courses.py)和[DSH 讨论回归](../../tests/test_dsh_bridge.py)。
