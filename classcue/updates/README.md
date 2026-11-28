# 应用更新

[更新路由](../../api/updates.py) 提供版本、公告、下载与安装入口。[桌面宿主](../../scripts/desktop_app.py) 准备安装，退出后由[独立更新进程](../../scripts/app_update_worker.py) 完成文件替换。[发行脚本](../../scripts/release.py) 使用同一套签名和清单规则生成更新工件。

| 文件 | 职责 |
|---|---|
| [center.py](center.py) | 检查签名更新源和公告，管理下载、暂停、续传与安装计划。 |
| [install.py](install.py) | 校验更新包和安装计划，准备独立进程快照，替换程序并处理失败回滚。 |
| [security.py](security.py) | 供发行端和客户端验证签名、受管理路径、安装清单和运行时兼容性。 |
| [version.py](version.py) | 从 `pyproject.toml` 读取应用和发行共享的版本。 |

- 发现新版后下载，暂停后继续时复用已有片段，安装前校验完整文件。 [续传与校验测试](../../tests/test_updates.py)
- 应用退出后，独立进程从安装准备阶段保存的代码快照执行。替换失败可恢复旧程序，课程数据库继续保存在原位置。 [安装和恢复测试](../../tests/test_updates.py)
- 生成发行包时校验清单和签名格式。 [发行检查测试](../../tests/test_release_gate.py)
