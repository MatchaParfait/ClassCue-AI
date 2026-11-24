# 课程身份

`__init__.py` 管理课程 ID、视频库文件夹绑定及改名同步。`VideoStore` 建好视频库表后初始化课程表和改名触发器。已有数据库沿用 `study_courses` 及原有 ID。

课程资料入口通过 `StudyCourseStore` 建立或更新绑定，并组合身份与未删除文档、题目的计数。写入由调用方提供事务。目录删除历史也用原事务保存和恢复绑定，资料页和历史记录都能继续认出同一门课。[资料兼容测试](../../tests/test_study_courses.py) · [目录撤销与重做测试](../../tests/test_library_undo.py)

各入口有自己的文件夹范围。Codex 视频片段向上找到最近的课程绑定。MCP 目录为每个文件夹显示其自身绑定或 `folder:<id>`，展开时递归列出视频。综合搜索从外到内显示全部祖先课程名称。[视频片段测试](../../tests/test_codex_video_clip.py) · [MCP 课程测试](../../tests/test_course_tools.py) · [综合搜索测试](../../tests/test_library_search.py)
