# V07 ASR 模型准备、进度和恢复

检查点 [68ba191](https://github.com/MatchaParfait/ClassCue-AI/commit/68ba19174ec8e29cf7e636e8664396784e97f49f)，原分支基于 `b9cff70`，Round 1 不含此分支。以下命令从本卡 SHA 的独立 checkout 运行，集成后换成 Round 2 的确切 HEAD 重跑。侧重模型列表、任务抽屉与下载恢复的状态一致。

## 用户入口与动作

1. 顶栏「设置」 → 「ASR 模型」。选中不同引擎/设备，用夹具分别打开正常可用、不可用、未下载和已准备。按钮禁用原因不能靠颜色表达；不保存不可用的选择。
2. 在模拟的「准备模型」中观察获取清单、下载权重、校验、完成。未知总量没有 `aria-valuenow`，已有确定进度时能核对百分比。切阶段不要让卡片和暂停/继续命中区跳动。顶栏/抽屉进度和模型卡一致。
3. 在卡片和抽屉各做暂停/继续；模拟中断、SSE 重连和清理失败，查原状态及重试可恢复。取消或清理只作用于夹具所选项，不删真实缓存。录屏注明模拟，按「选择 → 准备 → 暂停/恢复或失败」呈现。

## 可执行的验收与证据

```powershell
node tests/run_validation.cjs --build --serve -- node tests/frontend_asr_settings.cjs
node tests/run_validation.cjs --build --serve -- node tests/frontend_preparation_progress.cjs
node tests/run_validation.cjs --build --serve -- node tests/frontend_download_controls.cjs
```

这些浏览器用例均模拟模型状态和请求，不走真实下载。后端合同可单跑 `uv run --locked python -m pytest tests/test_model_download_api.py tests/test_model_downloads.py -q`。同构建可用 `--run-dir` 复用本轮构建，第二次去掉 `--build`，保留 `--serve`。留阶段画面、坐标和请求，明确能否重试与恢复；只有在独立授权环境才能另验磁盘、真实下载、GPU 和 Windows Runtime。关掉模拟服务和测试浏览器，不清理任何模型目录。
