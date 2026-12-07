# 发行与公告

[发行工作流](../.github/workflows/release.yml)负责构建、签名和发布 Windows 安装包。[发行清单](../release_manifest.toml)列出包内源码和资源，前端由工作流构建后加入。

## 发布稳定版

1. 更新 `pyproject.toml` 的版本、`uv.lock` 和 `release/notes.md`。提交后推送对应的 `v<版本>` 标签。
2. 在 Actions 中查看发行草稿。下载 ZIP、安装器和签名描述文件，确认签名后用隔离环境验证安装、启动和兼容版本的更新。
3. 运行 **Release And Announcements** 的 `finalize`，填写标签、待发布提交及经核对的 ZIP 和安装器 SHA-256。发布后用旧正式包检查更新。

签名需要与 `release_config.json` 公钥匹配的私钥。CI 使用 Secret `RELEASE_SIGNING_KEY`，并设置变量 `ENABLE_SIGNED_RELEASES=true`。已有发行身份从安全备份恢复私钥。私钥应留在受保护的存储中。

仅刷新签名更新源可运行 `refresh-feed`。公告在 `announcements.json` 中维护。仅供全新安装的测试包使用 [Test Release 工作流](../.github/workflows/test-release.yml) 和 `test-notes.md`。

## 验证与恢复

用 `python scripts/release.py verify <ZIP文件路径>` 验证签名及文件哈希。发行校验和更新回归见 [tests/test_release_gate.py](../tests/test_release_gate.py) 与 [tests/test_updates.py](../tests/test_updates.py)。

应用内原地升级要求依赖和数据格式兼容。更新失败时先正常退出 ClassCue 并确认后端停止。保留完整安装和外置视频库备份。应用更新备份位于 `.runtime/updates/backups/`，其中的程序文件与数据库快照应分别核对。更新机制和回滚范围见[应用更新模块](../classcue/updates/README.md)。
