# V06 平板连接、传输与学习同步

## 当前默认构建：平板入口暂停

视频库的「连接平板」、文件夹快捷键和视频菜单内的「发送到平板」都只打开开发提示，不能扫描设备、传输或同步考点。内部窗口事件也走同一入口。键盘应能关掉提示并回到原按钮；不能影响本机学习包及复习。

```powershell
node tests/run_validation.cjs --build --serve -- node tests/frontend_tablet_paused.cjs
```

## 保留的实际连接实现（仅显式启用的开发构建）

以下为恢复前的兼容性验收，不属于默认构建已通过的能力。只在隔离测试构建设置 `VITE_ENABLE_TABLET_TRANSFER=true` 后运行旧版浏览器流程，默认发布构建不要设置。真实硬件还需按代表机型验证连接、权限、传输中断恢复及双向修改冲突。

检查点 [cfece78](https://github.com/MatchaParfait/ClassCue-AI/commit/cfece785f9485196ba0ad2bec284a6cf864816b9)，原分支基于 `b9cff70`，Round 1 不含此分支。以下命令从本卡 SHA 的独立 checkout 运行，集成后换成 Round 2 的确切 HEAD 重跑。读出设备能力和连接状态与实际外发不同。

## 用户入口与动作

1. 视频库打开「连接平板」，核对可访问对话框名称、关闭焦点和 390 宽滚动。使用合成设备模拟未连接、已连接与能力不可用状态，检查不能发送时原因可见；不搜索或配对实际设备。
2. 给「发送课程」和「学习修改同步」各分配一个合成任务。进度、成功或失败清楚跟着相应的任务；失败不是可点击的已完成状态。模拟传输报错要留下可读信息，窄屏也能用键盘/触控到达结果。
3. 进入同步冲突预览：选择前禁止确认；选择保留哪一端之后，模拟一次失败，选项保留且可重试。确认只向夹具发送该冲突的选择；重试后为等待对端确认，不等于已把真视频传出去。录屏按「打开 → 冲突 → 失败 → 重试」排序。

## 可执行的验收与证据

```powershell
npm --prefix frontend test -- src/components/DeviceTransferDialog.test.tsx
node tests/run_validation.cjs --build --serve -- node tests/frontend_device_study_sync.cjs
```

- 这条浏览器用例全程拦截设备 HTTP 请求，检查 1440/1280/390 宽、冲突选择、失败后保留草稿和合成 payload。后端可另跑 `uv run --locked python -m pytest tests/test_device_transfers.py -q`，不把它算作真实电脑和平板互传。
- 发布前需独立桌面安装、独立设备和明确允许的合成文件核对发现、连接及真传输。本地图未运行该环节。擦除临时夹具、测试浏览器；不改其他配对，不把设备标识或局域网地址放入公开证据。
