# ClassCue-AI 界面验收地图

这份公开工程指南用现有测试工具验证**用户能否从真实入口完成一件事**。先保证功能和状态没变，再对比视觉。新方案没有更快、可达性没有提升的证据时，只描述实际看到或量到的差异。视觉原则见[前端视觉语言](../frontend-visual-language.md)。

## 功能地图

| 编号 | 从哪里开始 | 首要验收 | 本地图建立时的覆盖 |
| --- | --- | --- | --- |
| [V01 搜索到回看](search-review.md) | 视频库顶栏；打开文件夹后的工具栏 | 不串范围，键盘跳到正确视频和时间 | Round 1 真实生产构建 + 本地 API、合成视频 |
| [V02 课程复习](review.md) | 打开「可复习」视频 | 字幕、考点、例题、书签、视频标签仍可操作 | Round 1 已包含复习页；验过的独立检查点见卡片 |
| [V03 视频处理与批量入口](processing.md) | 导入视频、选中多条、导入文件夹 | 保存召回方案时卡片不跳；PPT 框选保留原坐标 | Round 1 已包含处理页；付费处理未跑 |
| [V04 设置](settings.md) | 顶栏「设置」 | 键盘焦点可见，分类切换不丢草稿 | Round 1 已包含设置；原生宿主待验 |
| [V05 任务抽屉](tasks.md) | 顶栏「任务」 | 开合、重试、进度和状态语义不变 | 独立分支已验；需在 Round 2 集成后复跑 |
| [V06 平板连接](tablet.md) | 视频库「连接平板」 | 默认仅显示开发提示，不请求设备 API | 真实连接待跨厂商验证；保留独立开发构建的验收步骤 |
| [V07 ASR 模型](models.md) | 设置 → ASR 模型 | 多阶段状态不跳，暂停/恢复正确，禁用有依据 | 独立分支已验；真下载、GPU 未验 |

证据等级要写清楚：**真实 API**是产品 UI 请求本轮 FastAPI 与 SQLite，媒体仍为合成；**模拟**是在测试进程注入状态或拦截 API，不能证明设备、网络服务或模型在工作；**Windows 桌面**要在安装了 WebView2 的独立测试安装中实际操作。不要把其中一种算成另一种。

## 启动：只使用本轮合成库

在带本地图的验收分支，按[贡献指南](../../../CONTRIBUTING.md)准备 Node.js 24、Python 3.12、`uv` 和 Git。以下命令从独立、没有日常数据的干净 checkout 根目录运行（Windows PowerShell 示例）：

```powershell
uv sync --locked --group dev
npm --prefix frontend ci
npm --prefix frontend install --no-save --package-lock=false playwright
$env:CLASSROOM_TEST_PYTHON = (Resolve-Path ".venv/Scripts/python.exe").Path
$env:CLASSCUE_TEST_RUNS_ROOT = Join-Path ([System.IO.Path]::GetTempPath()) "ClassCue-visual-runs"
$env:CLASSROOM_BROWSER_EXECUTABLE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
node tests/run_validation.cjs --label visual-verification --build -- node docs/engineering/visual-verification/verify-search.cjs
```

如使用已有的 Playwright，设置 `CLASSROOM_PLAYWRIGHT_MODULE` 为其模块绝对路径。也可不指定浏览器路径，在 `frontend` 内运行 `npx playwright install chromium`，使用 Playwright 自带 Chromium（须支持合成视频的 H.264/AAC）。Linux 上将解释器换成相应的 `.venv/bin/python`。旧浏览器脚本仍以 Windows Edge 为主，不能因 V01 可在 Linux 执行就认为所有脚本都可移植。

`run_validation.cjs` 负责 TypeScript、生产构建和仓库外的产物目录。`verify-search.cjs` 把构建和所需 Python 源码复制到一次性安装，调用既有 `tests/fixtures/workbench_server.py`，由真实 FastAPI 同源提供页面、字幕和视频。它不会复用开发服务或读取真实视频库。`--port 19322` 可附在最后指定独占端口；端口被占用就失败，不接管其他服务。并行时默认随机端口、不同浏览器上下文及不同合成库。启动环境不要带 `.env`、真实 API 密钥或 `VITE_API_BASE_URL`。

### Doctor

脚本进入点击步骤前，核对下列信息并在日志输出 `Doctor OK`：

- 启动的是本轮子进程；`/api/health` 与 `/api/library/status` 返回同一库身份。
- 数据目录确实位于本轮临时库，存在 24 个合成视频、无运行中的处理任务。
- `/__classroom/frontend-identity` 是静态生产构建，根页面哈希与本次构建一致。

不满足时不继续点击。先查看本轮 `fixture.log` 和构建日志；修复启动、依赖、数据或端口冲突后，再用新实例复测。后续卡片如用独立脚本，采用该脚本已有夹具，不要把 `FRONTEND_URL` 改指日常软件。

## 驱动、留证、清理

按功能卡从按钮、键盘和真实入口驱动；定位优先用可访问名称，必要时用现有语义类名。证据既要看得到动作/结果，也要校验对外可观察的副作用，例如实际视频时间、记录内容、请求序列。V01 只放行应用正常的合成库初始化和续看写入；其他卡片需要试写时也仅使用合成库或模拟 API。禁止真实存储迁移、付费 ASR/AI、模型下载、配对真平板或安装更新。

- V01 打印 `Evidence:` 目录。保留 `checks.json`、`01–04` 的 PNG 以及必要的日志；失败时保留 `failure.png`。可设 `CLASSCUE_RECORD=1` 用 Playwright 录制全过程，并用 `CLASSCUE_MOTION=normal` 恢复正常动画；录制需要本机已安装 Playwright 对应的 FFmpeg。默认减少动效，便于稳定断言，不默认录制。
- A/B 对照先冻结原版（`94f3c92`）和候选，各用独立 checkout。旧版本没有 helper；将本分支的 `docs/engineering/visual-verification/verify-search.cjs` 原样复制到两份 checkout 的同一路径（先创建该目录），不加入索引、不改产品。各自从根目录执行同一启动命令，各自产生构建和合成库。核对 `checks.json` 的 commit、`trackedChanges: false` 和同一 `helperSha256`。实测此方法在原版和 Round 1 可用。
- 录 A/B 按卡片动作顺序，固定合成数据、视口、浏览器和偏好，先录原版再录候选。每段记源 commit、时间码、动作编号和实际结果；失败片段单独标出。不提交视频、截图、真实课件、数据库、日志或私有访问链接。
- 脚本在通过或抛错时关闭本轮浏览器和子进程，确认端口可重新绑定，只移除本轮一次性安装/数据库，验证证据仍存在。构建和报告按轮保留。系统强制终止后，先按日志核对进程和端口再清理该轮临时文件，禁止按进程名结束服务或删整个测试根目录。
- 只验证文字地图的修改，检查链接、脚本语法和差异；不需要全量生产测试或录制。更改可执行的卡片，至少按卡片的完整流程实跑一次，不能只通过静态检查。

## 什么时候跑、怎么更新

- **日常快速检查**：继续使用已有单测、后端文件筛选和生产构建。视觉变更碰到哪个流程，就选跑哪张卡；V01 可作为按需冒烟检查，不给每次 push 增加录屏或全量桌面回归。
- **冻结改版基线**：在独立 checkout 固定 SHA，先走一遍真实流程以记录已知行为。候选用相同夹具重复。检查业务结果、焦点、命中区和目标响应是否一致；视觉可单独回退。未跑的功能、操作系统与真实设备明确标注，减少动效另验。
- **按检查点执行**：本地图是在 Round 1 `7999213` 的内容上新增，单独合入地图不会带来任务、平板或模型的视觉改动。V05–V07 在各自标注的独立分支上执行；集成 Round 2 后再用集成提交的 checkout 复跑并记新 SHA。
- **维护地图**：路由、控件、数据前置条件或脚本发生改变时，先对读代码，再从实际入口重跑受影响卡片。描述过时改文档；测试夹具/驱动未覆盖，补驱动并重跑；若用户原路径真的失败，记录为产品回归，不能靠更改预期使其通过。先清理每次失败留下的实例，再重试。
- 测试覆盖与触发频率是两个决定。当前不改 Workflow，Windows 桌面、真实硬件和按需录制保留在发布/验收环节。

方法参考 [PR #42](https://github.com/MatchaParfait/ClassCue-AI/pull/42) 所列的 [create-verification-skill](https://github.com/cursor/plugins/tree/main/pstack/skills/create-verification-skill) 与 [maintain-verification-skill](https://github.com/cursor/plugins/tree/main/pstack/skills/maintain-verification-skill)。无需安装或运行外部 Skill。
