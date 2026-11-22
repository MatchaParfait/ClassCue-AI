# 视频导入

普通视频和副视角都可从本机路径或浏览器上传。两种入口共用导入操作 ID 和入库流程，由同一个执行器协调任务锁、登记、取消、暂存清理和回执。

| 文件 | 负责什么 |
| --- | --- |
| [execution.py](execution.py) | 协调来源准备、入库和收尾。副视角登记并绑定到主视频后才生成成功回执。 |
| [operation.py](operation.py) | 记录操作 ID、副视角所属的主视频、取消状态和本次导入拥有的暂存文件。负责登记前的取消检查、清理重试和结果确认。 |
| [upload.py](upload.py) | 分块写入浏览器上传的数据，检查大小和空文件，等待磁盘操作完成后关闭资源。 |
| [\_\_init\_\_.py](__init__.py) | 标识 `classcue.video_import` 是一个 Python 包。 |

从 HTTP 入口进入后，先看 `execution.py` 如何推进导入，再看 `operation.py` 如何协调取消和清理。视频库模块负责托管文件登记。视频库页和处理页共用普通导入的队列和回执，播放器里的副视角设置按主视频找回副视角操作。 [HTTP 入口](../../api/main.py) · [视频库模块](../video_library.py) · [普通导入控制器](../../frontend/src/hooks/useVideoImport.ts) · [副视角设置](../../frontend/src/components/SecondaryViewControl.tsx)

副视角绑定失败时保留已登记文件和原有绑定。重试同一文件时可复用已登记的视频。回到播放器时按当前绑定显示副视角，回执用于确认上一轮导入的结果。
