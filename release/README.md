# 发行与公告

[发行工作流](../.github/workflows/release.yml)负责构建、签名和发布 Windows 安装包。[发行清单](../release_manifest.toml)列出包内源码和资源，前端由工作流构建后加入。

## 发布稳定版

1. 在 `main` 更新 `pyproject.toml` 的版本、`uv.lock` 和 `release/notes.md`。通过发行 PR 把 `main` 合入 `product`，保留合并提交。稳定版紧急修复直接通过 PR 合入 `product`，随后同步回 `main`。
2. CI 通过后，由发行维护者在准备发行的 `product` 提交上创建并推送 `v<版本>` 标签。正式发行工作流在签名前检查标签是否指向 `product` 历史中的提交。
3. 在 Actions 中查看发行草稿。下载 ZIP、安装器和签名描述文件，确认签名后用隔离环境验证安装、启动和兼容版本的更新。
4. 在 Actions 的 **Release And Announcements** 中选择 `product`，运行 `finalize`，填写标签、待发布提交及经核对的 ZIP 和安装器 SHA-256。发布后用旧正式包检查更新。

新发行的便携包名为 `ClassCue-AI-<版本>-Windows-x64-Portable.zip`，与 `ClassCue-AI-<版本>-Windows-x64-Setup.exe` 区分。填写发行说明时使用本次版本的实际附件名。历史附件无需改名或重传：更新客户端使用签名描述里的文件名和下载地址。

签名需要与 `release_config.json` 公钥匹配的私钥。将 `RELEASE_SIGNING_KEY` 保存到 GitHub 的 `stable-release` 环境，仅允许 `product` 分支和 `v*` 标签使用，并设置仓库变量 `ENABLE_SIGNED_RELEASES=true`。已有发行身份从安全备份恢复私钥。

仅刷新签名更新源时，选择 `product` 并运行 `refresh-feed`。公告在 `product` 的 `release/announcements.json` 中维护，合并后会刷新更新源。`main` 上的定时任务会请求 `product` 执行同一刷新操作。

仅供全新安装的测试包使用 [Test Release 工作流](../.github/workflows/test-release.yml)。工作流按检出版本和实际 ZIP 生成测试草稿的下载说明；`test-notes.md` 是 test-0.2.3 的历史说明，不用于新草稿。每个测试包有独立的签名身份，需要解压到新目录测试，不支持接入正式版自动更新。

## 验证与恢复

用 `python scripts/release.py verify <ZIP文件路径>` 验证签名及文件哈希。发行校验和更新回归见 [tests/test_release_gate.py](../tests/test_release_gate.py) 与 [tests/test_updates.py](../tests/test_updates.py)。

应用内原地升级要求依赖和数据格式兼容。更新失败时先正常退出 ClassCue 并确认后端停止。保留完整安装和外置视频库备份。应用更新备份位于 `.runtime/updates/backups/`，其中的程序文件与数据库快照应分别核对。更新机制和回滚范围见[应用更新模块](../classcue/updates/README.md)。


### Windows 离线卸载器

Windows 发行打包命令会用独立的哈希锁 `release/uninstaller-build.lock` 构建自包含的 `scripts/Uninstall.exe`，再把生成文件纳入 ZIP 的发行签名清单。它不使用应用的 Python 环境，构建依赖也不进入项目的 `uv.lock`。不要把 EXE 移到 ZIP 根目录：已发布的 v0.3.3 更新器接受 `scripts/`，不接受新增的根目录 EXE。Setup 从校验后的 ZIP 安装标准 Inno 卸载入口和带校验的内部交接副本。安装后不启动应用也可以卸载。

正常安装版和便携版只显示一次 Windows 最终确认，只有明确选「是」才允许清除本副本管理的数据。安装版的静默卸载、由旧安装器处理的兼容卸载以及应用内更新不走这条数据清理路径。候选包由 [外置卸载器回归测试](../tests/test_external_uninstall.py) 在隔离的 Windows 桌面上验证；不要对实际使用的安装进行清理测试。
