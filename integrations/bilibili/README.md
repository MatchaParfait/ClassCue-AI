# B 站浏览助手

在 Codex 里发一张题图或贴上题干，查找 B 站上的例题讲解。找到可核实的内容后，可以直接跳转到对应分 P 和讲解时间。插件可以独立于 ClassCue 应用运行。

## 快速安装

需要 Windows、Codex Desktop、可在 PowerShell 中运行的 Codex CLI 和 Python 3.11 或更新版本。

1. 打开 [ClassCue-AI 的 GitHub 仓库](https://github.com/MatchaParfait/ClassCue-AI)，选择 **Code → Download ZIP** 并解压。已有源码副本可直接使用。
2. 在仓库根目录打开 PowerShell，依次运行下面三条命令。

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\integrations\bilibili\scripts\setup.ps1
   codex plugin marketplace add .
   codex plugin add bilibili@classcue
   ```

3. 重开 Codex Desktop。

## 试一次

在新聊天里发送这句即可检查连接：

> 用 B 站浏览助手搜索「Python 入门」，列出前三个视频的标题和链接。

看到插件返回的 B 站视频标题和链接，就说明连接成功。这一步只查公开搜索结果，无需先扫码或读取字幕。

接着可以附一张题图或粘贴题干，问「帮我在 B 站找这道题的讲解，给我分 P 和可以直接跳转的时间。」

[扫码登录、更多用法与安装说明](INSTALL.md) · [开发、测试与工具参考](DEVELOPMENT.md) · [MIT 许可证](LICENSE)
