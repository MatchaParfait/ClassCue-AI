# 设备交换与学习同步

设备传输路由处理配对、授权发送、传输和同步。Windows 适配使用 WPD 独立进程。 [入口](../../api/device_transfers.py)

| 文件 | 职责 |
| --- | --- |
| [protocol.py](protocol.py) | 身份、签名和交换协议。 |
| [store.py](store.py) | 本机传输日志及回执。 |
| [transfers.py](transfers.py) | 配对、发送和续传。 |
| [study_sync_tasks.py](study_sync_tasks.py) | USB 学习状态同步任务。 |
| [study_sync.py](study_sync.py) | 变更合并、冲突及同步基线。 |
| [share.py](share.py) | 读取、校验与写入 v1 学习记录交换包。 |
| [single_share.py](single_share.py) | 桌面单视频导出预检与题目遗漏确认。 |
| [wpd.py](wpd.py) | Windows USB 传输适配。 |
| [wpd_worker.py](wpd_worker.py) | 独立 Windows 设备工作进程。 |

### 业务用例

已配对的电脑向设备发送学习资料。连接中断后由原有传输记录识别进度并继续。 [回归测试](../../tests/test_device_transfers.py)
