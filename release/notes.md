# ClassCue-AI 0.3.2

**推荐下载 [Windows x64 安装器（Setup.exe）](https://github.com/MatchaParfait/ClassCue-AI/releases/download/v0.3.2/ClassCue-AI-0.3.2-Windows-x64-Setup.exe)。**

运行安装器，选择一个空文件夹。如果模型和视频沿用默认位置，建议安装盘剩余空间超过 20 GB，课程视频较多时还要按视频的总大小多留空间。安装后会创建桌面和开始菜单快捷方式，完成页可直接打开 ClassCue-AI。支持 Windows 10/11 x64，需要 WebView2。首次启动联网准备 Python 和运行依赖，字幕模型按需下载。

委托 Agent 安装时，请在运行 `Setup.exe` 前确认安装目录。如果用户尚未指定目录或同意默认位置，先询问一次并说明上述空间建议。确认后可通过安装向导或 `/DIR` 指定目标目录。完整步骤见[第一次使用](https://github.com/MatchaParfait/ClassCue-AI#第一次使用)。

附件 `ClassroomVideoStudy-0.3.2-windows-x64.zip` 是便携版，也供应用内更新使用。选择便携版时，完整解压到独立目录，再双击 `启动课堂重点复习.cmd`。

本次建议全新安装。请保留历史版本目录作为备份。

- 新手引导会提示如何准备字幕模型，也可通过课程 MCP 让 Agent 按硬件选择并准备模型。
- 支持字幕检索、书签、续看、题目标记、视频副视角和 PPT 提取。
- 修复用 `Delete` 关闭视频标签后，继续切换时键盘焦点可能被拉回视频库的问题。
- 可通过 USB 将视频和学习资料发到平板，并同步考点与考题修改。
