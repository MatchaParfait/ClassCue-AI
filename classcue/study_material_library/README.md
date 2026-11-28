# 历史学习资料导出

[archive.py](archive.py) 从旧库读取资料、框题与资源，生成一个带索引的 ZIP。[导出命令](../../scripts/export_study_materials.py) 默认读取当前安装的活动视频库，支持读取指定备份。应用启动时只初始化 [课程身份](../course_identity/README.md)。

例如升级后需要查找旧 PDF 中框选的题目，可打开导出包的 `index.json` 查看题目页码，再用 PDF 阅读器打开对应原文件。[操作说明](../../docs/features/study-materials.md) · [导出测试](../../tests/test_study_material_archive.py)
