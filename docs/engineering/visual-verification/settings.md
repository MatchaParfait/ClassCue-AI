# V04 设置分类、键盘焦点和未保存修改

## 用户入口与动作

1. 从库顶栏打开「设置」。用 Tab/Shift+Tab 到「设置分类」，Enter 进入「AI 服务」，检查只有一项 `aria-current="page"`、焦点清晰且不被悬浮层挡住。转到「存储与导入」「桌面设置」再返回；窄窗口内标题、选中项和可操作按钮不能横溢或被裁掉。
2. 用合成配置编辑「模型名称」；切分类或打开/关闭搜索，返回仍保留未保存文字。尝试离开时应看到询问；取消后仍可修改。模拟保存失败要保留草稿；放弃不应写入；确认保存后核实保存请求与重新进入时的值。
3. 用快捷键设置和减少动效分别确认键盘焦点、关闭动作与状态不依赖动画。视觉允许淡入和选中底板移动，不移实际按键位置，也不让装饰捕获点击。录屏从打开设置开始，保留第一次 Tab 与取消离开的画面。

## 可执行的验收与证据

```powershell
npm --prefix frontend test -- src/pages/SettingsPage.test.tsx src/pages/SettingsPage.unsaved.test.tsx
node tests/run_validation.cjs --build --serve -- node tests/frontend_unsaved.cjs
```

- 上述浏览器脚本拦截 API 写入，模拟草稿、失败和恢复。用相同构建加跑 `tests/frontend_shortcuts.cjs` 验键位冲突和焦点语义。原生桌面桥为模拟，不等于系统热键、托盘或本机目录权限；`tests/desktop_smoke.cjs` 是独立 Windows 验收入口。
- 本轮设置检查点 `3444e33`，已进入 Round 1 `7999213`；使用独立浏览器，并以键盘截图、`activeElement`、保存/取消请求及草稿值为证。不得填写真实密钥、移动真实存储或启动更新。本轮完成后关浏览器和临时服务，不清理系统配置。
