# V05 顶栏状态和任务抽屉

检查点 [702d65f](https://github.com/MatchaParfait/ClassCue-AI/commit/702d65fc24a7d37e0522b2eba3f8badcbe14aeeb)，原分支基于 `b9cff70`，**不是** Round 1 的一部分。以下命令从此 SHA 的独立 checkout 运行，集成后换成 Round 2 的确切 HEAD 重跑。

## 用户入口与动作

1. 在库或复习页打开顶栏「任务」（可访问名称「查看任务详情」）。打开时焦点进抽屉、关掉/Esc 回到触发器；复习页的播放器和当前时间不被抽屉开合破坏。打开/关闭录成一段。
2. 用夹具演示空、运行、等待 API、资源暂停、失败、完成与历史任务。切到一条已知进度的任务，数值/阶段/原因应一致；未知总量不能伪装成确定百分比。模拟查询失败可重试，不产生重复提交；停止、继续、失败后重试等行为要由任务能力和状态决定。
3. 390～640 宽检查抽屉；下载活动时再检查 **760 / 761 / 768 / 804 / 805** 宽的顶栏，「设置」必须可见、可点击且 `document.documentElement.scrollWidth === innerWidth`。在 320 宽放一条超长暂停模型文件名，核对不挤掉状态/动作。强制颜色模式下进度条仍可辨；减少动效时操作结果不变。

## 可执行的验收与证据

```powershell
npm --prefix frontend test -- src/components/TaskCenter.test.tsx src/components/TaskCenter.search.test.tsx src/components/TaskDetails.migration.test.tsx
node tests/run_validation.cjs --build --serve -- node tests/frontend_workbench.cjs
```

- workbench 脚本含任务模拟、重试、停止、资源暂停以及焦点，不在此触发实际付费任务。后端任务规则可单跑 `uv run --locked python -m pytest tests/test_recent_jobs.py tests/test_job_queue_controls.py -q`。
- 留进度/错误文字、关闭焦点和 mock 请求列表；同一状态动作只发一次。不同模块的新状态要用独立夹具补验，不把截图当作后台队列已运行。仅清理本轮服务、临时任务和测试浏览器。
