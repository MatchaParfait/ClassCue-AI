# 贡献指南

## 开发环境

应用的 Python 模块位于 `classcue/`；`api/` 存放 HTTP 路由；`scripts/` 存放
启动、准备和发行工具。请使用类似
`from classcue.video_store import VideoStore` 的包导入方式，并将新的应用模块
放在对应的包目录中。前端位于 `frontend/`，回归测试位于 `tests/`。

模块入口和约束见相应目录的 README。应用启动见[项目 README](README.md)，
独立启动后端见 [API README](api/README.md)，签名和打包见[发行 README](release/README.md)。

请使用与 CI 一致的 Windows、Python 3.12 和 Node.js 24 环境。先安装 `uv`，
然后运行：

```powershell
uv sync --locked --group dev
python scripts/check_repository_hygiene.py
Push-Location frontend
npm ci
Pop-Location
```

提交前在本机验证受改动影响的部分。纯文档或截图修改检查链接、图片和差异即可。
后端修改用 `python -m pytest` 指定相关测试，前端修改用 `npm --prefix frontend test -- <测试文件>`
运行相关用例。涉及构建配置、共享依赖或跨模块行为时，按影响扩大验证范围。

PR 合并前须通过 GitHub Actions 的必需检查。开发分支由 PR 触发 CI，
不另跑一次推送检查。推送到 `main` 和 `product`、以及面向 `product` 的
PR 始终跑全量。面向 `main` 的 PR 若仅新增或修改 `CONTRIBUTING.md`
或 `docs/engineering/` 的普通 Markdown 文件，且没有改动发行包内的文件，
可走只跑仓库卫生检查的文档快路径。根 README、删除、改名、混合改动和
无法可靠判定的变更仍跑全量。

全量 CI 按测试文件把后端 pytest 分配给多台 Windows Runner。`test` 检查要求所有分组通过，并核对
每个收集到的测试用例恰好分配一次。排查分组不均时，可用 Windows 全量
pytest 的 JUnit 报告更新 `tests/ci_shards.py` 中的文件耗时。

需要在本机重现整套后端测试、前端测试和生产构建时，可运行
`node tests/run_validation.cjs --full`。
如果使用独立测试环境，先将 `CLASSROOM_TEST_PYTHON` 设为该环境的解释器。

运行时依赖在 `pyproject.toml` 中声明。依赖发生变化时，请运行 `uv lock` 并提交
更新后的 `uv.lock`；一键启动器使用该锁定文件和隔离的 `.runtime` 环境。
不要提交 `.runtime`。

### 按需使用的验证工具

需要为项目建立可重复的实测流程时，手动使用[创建验证流程](.agents/skills/create-verification-skill/SKILL.md)；已有功能地图时，可用[维护验证流程](.agents/skills/maintain-verification-skill/SKILL.md)逐项核验。配套的 Notes 是虚构示例，不是 ClassCue 的实测记录。这两份工具仅供贡献者使用，不随应用发行。

## 拉取请求

- `main` 是默认开发分支，功能和常规修复的 PR 都提交到 `main`。
- `product` 是稳定发行分支。计划发行时通过合并提交把 `main` 合入 `product`，保留两条分支的共同历史。稳定版紧急修复从 `product` 开分支，合入后把修复同步回 `main`。
- 保持改动聚焦，并为变更后的持久化逻辑或处理流水线补充测试。
- 功能、公共入口或模块边界变化时，更新对应 README 的现行说明。
  参数以工具定义为准，改动历史查 Git。
- 不要提交 `data/`、`projects/`、`.env`、提取出的音频、视频、模型或 API Key。
- 问题报告、测试、截图和文档只能使用匿名化或合成的媒体与字幕。
- 生成图片、恢复的资源、ASR 运行结果、日志和任务缓存保留在本机；
  只有经过审阅且确实需要的产品资源，才能复制到指定源码目录。
- 暂存明确的文件路径，或使用 `git add -p`；提交前检查
  `git diff --cached` 和 `git diff --cached --check`。未经审阅不要暂存整个工作区。
- 暂存新增或修改文件后运行 `python scripts/check_repository_hygiene.py`。
  该检查读取 Git 索引，因此每次暂存变化后都要重新运行。
- 仓库清理、CI 改动和无关的产品改动应拆分到不同提交中。
- 内部 Agent 指引和独立实验流程保持私有。应用中的字幕空间场景属于
  [前端字幕空间模块](frontend/src/cyberspace/README.md)。
- 新增运行时文件时更新 `release_manifest.toml`。公开测试、文档和构建辅助工具
  不会自动包含在便携应用中。

## 可选的浏览器回归测试

测试输出按运行时间归入仓库外的独立目录，可用 `CLASSCUE_TEST_RUNS_ROOT` 指定根目录。
浏览器验证使用本轮构建，例如 `node tests/run_validation.cjs --build -- node tests/frontend_review_sidebar.cjs`。
按命令输出找到结果和报告，进程退出后可按轮清理。

在 `frontend` 中安装 Playwright：

```powershell
npm install --no-save --package-lock=false playwright
```

然后针对隔离的测试服务运行 `tests/` 中的浏览器脚本。也可以将
`CLASSROOM_PLAYWRIGHT_MODULE` 设置为已安装的 Playwright 模块路径。
回归测试不得使用真实视频、凭据或付费服务。

## 安全与隐私

发现凭据泄露时，请私下报告给仓库维护者。不要在公开问题中发布真实的信息
用独立目录保存私人档案。整理公开仓库前，备份可达 Git 历史和需要保留的工作区文件并验证备份。
已经公开的凭据应先撤销或轮换。改写历史需要单独协调。
