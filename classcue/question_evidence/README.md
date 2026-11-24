# 本地题图证据

播放器截图、PPT 配图和题目分析共用这里的考点读取、图片校验、材料格式与指纹规则。视频库仍负责管理数据，题图流程在现有表和库作用域的 `question-captures` 目录保存关联和截图。

| 文件 | 负责什么 |
| --- | --- |
| [\_\_init\_\_.py](__init__.py) | 标识 `classcue.question_evidence` 包。 |
| [models.py](models.py) | 校验笔记和所选图片，检查截图与 PPT 的总数及重复项，解码静态 JPEG、PNG 或 WebP 并计算图片哈希。 |
| [storage.py](storage.py) | 按编号查找已有考点，使用固定的 JSON 编码生成原有格式的快照指纹。 |

从复习页上传截图时，[截图入口](../question_captures.py) 检查考点、时间和图片后保存。自动配图时，[配图入口](../question_visuals.py) 根据题目时间选择 PPT，复用截图保存逻辑和材料校验。手动绑定也从该入口更新主图。原有分析和 B 站检索仍通过原入口读取它们的历史快照。 [HTTP 入口](../../api/questions.py) · [题目分析历史](../question_store.py) · [B 站检索历史](../bilibili_store.py)

- **同一课件画面重复截图。** 相同考点、时间和图片重试时返回原截图编号，重新打开视频库后还能预览。 [截图与清理测试](../../tests/test_question_captures.py)
- **先按时间配图，再手动选择截图。** 重跑自动配图时保留手动选择。截图和配图模块在不加载 B 站模块的进程内可独立执行。 [配图测试](../../tests/test_question_images.py) · [导入边界测试](../../tests/test_question_evidence.py)
- **读取既有分析。** 相同输入仍得到相同快照指纹，课程和备注变化仍能让历史分析标为过期。 [指纹兼容测试](../../tests/test_question_evidence.py) · [历史测试](../../tests/test_question_analysis.py)
