# 课程身份

`__init__.py` 管理课程 ID、视频库文件夹绑定及改名同步。`VideoStore` 建好视频库表后初始化课程表和改名触发器。已有数据库沿用 `study_courses` 及原有 ID。

`service.py` 读取课程并管理建立或更改关联的事务，更改关联时一起保存撤销记录。目录删除历史也用原事务保存和恢复绑定。课程 API 访问状态独立于旧讲义数据。[课程绑定测试](../../tests/test_study_courses.py) · [目录撤销与重做测试](../../tests/test_library_undo.py)

各入口有自己的文件夹范围。按文件夹查询身份时，向上找到最近的课程绑定。MCP 目录为每个文件夹显示其自身绑定或 `folder:<id>`，展开时递归列出视频。综合搜索从外到内显示全部祖先课程名称。[MCP 课程测试](../../tests/test_course_tools.py) · [综合搜索测试](../../tests/test_library_search.py)
