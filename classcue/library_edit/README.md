# 视频库编辑与回收

[VideoStore](../video_store.py) 提供删除、撤销、重做与恢复中断删除的入口。
[history.py](history.py) 管理库内移动和排序历史、删除时的关联数据快照、文件回收以及撤销与重做。
Windows 整包回收继续由 [Windows 回收适配](../windows_recycle.py) 执行。

删除课程文件夹后，可撤销恢复原文件夹和视频；删除、移动与排序按历史顺序撤销与重做。
见[视频库历史测试](../../tests/test_library_undo.py)和[Windows 回收测试](../../tests/test_windows_recycle.py)。
