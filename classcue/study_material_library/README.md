# 历史学习资料导出

[archive.py](archive.py) 从旧库读取资料、框题与资源，生成一个带索引的 ZIP。[导出命令](../../scripts/export_study_materials.py) 默认读取当前安装的活动视频库，支持读取指定备份。应用启动时只初始化 [课程身份](../course_identity/README.md)。

从 ClassCue 安装目录打开 PowerShell，把活动视频库里的旧讲义和框题导出到一个新 ZIP：

```powershell
.\.runtime\venv\Scripts\python.exe -m scripts.export_study_materials .\学习资料备份.zip
```

源码环境可使用已配置好的 Python。读取另一份备份时用 `--database` 指定数据库，用 `--materials-root` 指定旧库的 `study-materials` 目录。通过 ZIP 的 `index.json` 可以查到题目原件、页码和选区。导出以只读方式访问旧库。[导出测试](../../tests/test_study_material_archive.py)
