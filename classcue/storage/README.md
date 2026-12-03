# 应用存储与维护

存储设置的路由协调资源目录和应用数据迁移。桌面启动器在重启时接续应用数据迁移。 [入口](../../api/main.py)

| 文件 | 职责 |
| --- | --- |
| [app_storage.py](app_storage.py) | 活动数据根与视频库。 |
| [directories.py](directories.py) | 媒体、模型和兼容位置。 |
| [storage_migration.py](storage_migration.py) | 媒体目录迁移及恢复。 |
| [application_data_migration.py](application_data_migration.py) | 应用数据重启迁移。 |
| [database_lease.py](database_lease.py) | 活动数据库租约。 |
| [sqlite_connection.py](sqlite_connection.py) | SQLite 连接和关闭。 |
| [cache_cleanup.py](cache_cleanup.py) | 扫描及清理可重建缓存。 |
| [install_cache.py](install_cache.py) | 给每个安装目标分配独立临时目录，验证成功后回收本次依赖下载和解包文件。 |
| [torch_packages.py](torch_packages.py) | 校验固定的 PyTorch 和 TorchAudio 安装包，向独立环境提供同卷硬链接并统计实际可释放空间。 |
| [cleanup_progress.py](cleanup_progress.py) | 资源清理的进度和停止。 |

### 业务用例

用户迁移应用数据后，启动器按已校验的位置打开对应数据库。已有迁移记录用于进程中断时恢复。 [回归测试](../../tests/test_application_data_migration.py)

用户先准备一个 GPU 功能，再准备另一个 GPU 功能，第二项复用同一卷的 PyTorch 文件。清理最后一个使用者时释放共享文件。[共享与清理回归](../../tests/test_shared_torch_packages.py)
