# 测试产物目录

测试、验收和验证构建使用同一套运行目录。每次独立调用创建新目录，
子进程继承父调用的目录；不同调用各有唯一编号，不覆盖历史证据。
业务断言和正式应用的数据目录不受此规则影响。

## 目录与保留

`CLASSCUE_TEST_RUNS_ROOT` 指定产物根目录，必须位于源码仓库外，
且不能经过符号链接或目录联接。未配置时使用仓库同级的
`.classcue-test-runs/<仓库名>/`。不要把它设置在任何 Git 仓库内。
日期和文件夹中的时间统一使用 UTC。Windows 旧编译器存在路径长度限制，
产物根目录应尽量短；pytest 的内部子目录也采用短名称。

```text
<产物根目录>/
  2026-11-17/
    001500Z-import-唯一编号/
      summary.md
      results/
      commands/
      backend/
      frontend/
      browser/
      desktop/
      temp/
```

`summary.md` 汇总调用状态、起止时间及可用的测试计数；
`results/` 保存机器可读结果，`commands/` 保存控制台日志。
目录中的测试名称截短以控制路径长度，摘要保留完整调用名称。
`running`、`incomplete` 不能理解为测试通过，也不能据此断定进程仍然存在；
强制结束后应核对进程和文件句柄。

完成复核并停止相关服务后，可以手动删除整轮目录。失败证据需要排查时先保留。
工具不自动清理历史轮次，也不搬动已有散落产物。
Python 环境、`node_modules`、模型和 npm／uv 等共享下载缓存不属于整轮删除范围，
继续在各自目录复用；输入的安装包和参考素材也不会被自动移动或删除。

## 测试入口

本机需要全量验证时，在仓库根目录运行 `node tests/run_validation.cjs --full`。
依次执行后端 pytest、单 worker 的前端 Vitest 和验证构建。每一步结束后才启动下一步，
三步共享同一轮产物目录。某一步测试失败时仍收集其余步骤的结果，整轮返回失败。
可用 `CLASSROOM_TEST_PYTHON` 指定已准备好的隔离解释器。

在仓库根目录运行：

```powershell
node tests/run_validation.cjs --label backend -- python -m pytest tests -q
npm --prefix frontend test -- --maxWorkers=2 --minWorkers=1
npm --prefix integrations/agent test
```

直接运行 `python -m pytest tests -q` 也会自动创建运行目录。
pytest 的 `tmp_path`、`tempfile`、缓存和 JUnit 报告统一归档。
仓库测试总是分配新的 pytest 子目录，不采用调用者传入的 `--basetemp`、
`--junitxml` 或 `cache_dir`，避免覆盖本轮其他产物或清空已有目录。
pytest 与 Vitest 的通过、失败和跳过明细可从各自的 JUnit 报告查看。

统一启动器接受 `--cwd <目录>`，并把 `--` 后的命令参数直接传给子进程，
不通过 shell 拼接。例如，可以从 ClassCue 的独立 MCP 目录运行测试。

```powershell
node tests/run_validation.cjs --label agent-mcp --cwd integrations/agent -- npm test
```

`CLASSCUE_TEST_RUN_DIR` 是父子进程共享的本轮目录，普通调用不需要手工设置。
要明确把后续命令放入已有轮次，使用 `--run-dir <已有轮次目录>`；
该目录必须带有属于当前源码仓库的运行标记。不同子命令仍各用独立输出子目录。

## 验证构建与浏览器

验证构建与正常产品构建分开：

```powershell
npm --prefix frontend run build:test
node tests/run_validation.cjs --label review-sidebar --build -- node tests/frontend_review_sidebar.cjs
node tests/run_validation.cjs --label video-import --build --serve -- node tests/frontend_workbench.cjs
```

`--build` 在本轮目录执行 TypeScript 检查和 Vite 生产构建，并记录成功的构建位置。
需要静态服务的脚本可加 `--serve`；启动器使用空闲的本机端口，
传递 `FRONTEND_URL`，命令结束后关闭服务。
已有构建可以通过 `--run-dir` 在同一轮复用，避免反复生成大副本。
正常的 `npm run build` 仍供产品使用。

直接读取构建页面的验收必须使用本轮构建，缺少构建时报错，
不会自动回退到共享 `frontend/dist`。使用外部 `FRONTEND_URL` 的脚本仍由调用者
提供隔离服务；独立启动的服务及生成器也应在同一运行上下文内启动。
Python 验收解释器可通过已有的 `CLASSROOM_TEST_PYTHON` 指定。
浏览器依赖继续由 `tests/playwright.cjs` 定位。

桌面验收把安装副本、合成视频和截图放入本轮目录。
自动在本轮创建含 `.runtime` 的新安装目录；后续 `start`、`inspect` 使用同一
`--run-dir` 和准备结果中的安装路径。发行隔离检查继续保留。

启动器处理取消时只停止所属命令进程树，并记录取消状态。
脚本自己启动的后台服务仍须在 `finally` 中停止；强制结束或外部服务没有退出时，
不能仅凭命令退出码认为目录已释放。
