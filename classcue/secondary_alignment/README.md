# 副视角时间对齐

从播放器的副视角设置发起任务。任务读取主字幕和副音轨，在确定结果后复核当前视频身份及偏移。 [入口](../../api/secondary_alignment.py)

| 文件 | 职责 |
| --- | --- |
| [matching.py](matching.py) | 字幕锚点、候选范围与偏移证据。 |
| [tasks.py](tasks.py) | 任务快照、工作进程及结果写入。 |
| [worker.py](worker.py) | 独立进程解码、识别和匹配。 |

### 业务用例

用户更换副视角或手动改偏移后，旧任务不会把已有设置覆盖掉。 [回归测试](../../tests/test_secondary_alignment.py)
