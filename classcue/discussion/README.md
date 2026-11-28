# 讨论

`classcue/discussion/` 保存桌面讨论共用的编码、错误类型和单题来源读取。Codex 和 DSH 各自管理桌面连接、工作区与讨论绑定。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 提供 `study_snapshot()`，在准备单题讨论时加载单题来源适配。 |
| `question_source.py` | 读取已保存的资料题或视频题图。首次准备生成快照，续开既有讨论只核对题目版本。 |
| `shared.py` | 提供 `BridgeFailure`，供 HTTP 路由读取错误码。`encode()` 保留 Unicode、字段顺序和紧凑格式，供 SQLite 绑定和片段指纹使用。 |

`clip_share.py` 管理片段 ID、授权范围、材料版本和分页。比如用户框选 `05:30–06:20` 后复制讲解指令，Agent 用 `read_clip` 读取选中的 PPT 和字幕，再按需补读。同一个 ID 持续指向原选区。旧片段讨论仍可从视频页打开原会话。参见[片段路由](../../api/clip_discussion.py)、[旧历史路由](../../api/codex_bridge.py)和[片段分享回归](../../tests/test_clip_discussion.py)。

打开已保存的单题时，`CodexBridge.prepare()` 和 `DshBridge.prepare()` 共用单题入口。比如一份包含正文和原图的资料题，首次准备会保留用户所选文字与裁剪图的次序。再次准备时按当前题目版本找到旧讨论，版本改变时需要明确新建。参见[Codex 桥接](../codex_bridge.py)、[DSH 桥接](../dsh_bridge.py)、[单题回归](../../tests/test_study_courses.py)和[DSH 讨论回归](../../tests/test_dsh_bridge.py)。
