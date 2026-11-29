# ClassCue-AI

课堂视频重点复习工具。

把长课堂视频整理成可以点击回看的复习重点。在本机生成字幕，借助 AI 筛选考点，减少反复拖动进度条、寻找老师讲解位置的时间。

适合整理课程录像、准备考试，以及复习自己有权处理的教学视频。面向 Windows 10/11 64 位系统，免费开源；AI 服务费用由所选服务商收取。

[下载软件](https://github.com/MatchaParfait/ClassCue-AI/releases/latest) · [反馈问题](https://github.com/MatchaParfait/ClassCue-AI/issues) · [MIT 许可证](LICENSE)

<p align="center">
  <a href="docs/screenshots/review.webp"><img src="docs/screenshots/review.webp" width="720" alt="重点复习：视频、字幕与考点同屏，点击考点回看对应讲解"></a>
</p>

截图来自实际界面，使用示例课程与演示数据，不代表实际识别效果或处理速度。

## 能做什么

- **自动生成字幕**：在本机识别课堂视频，语音模型按需下载，不必全部安装。
- **筛选复习重点**：提供高、中、低三档召回方案，按需要多找一些重点，或只保留更明确的考点；也可以根据老师的表达习惯自定义方案。
- **点击重点直接回看**：点击考点跳到对应讲解，支持切换上下一个重点、记住播放位置和标注重要程度。
- **整理多门课程**：用文件夹管理视频库，支持批量导入、子文件夹和全库搜索。
- **处理中断后继续**：复用已有字幕和成功的 AI 处理结果，减少重复识别与请求。
- **有线传送到平板**：通过 USB 把视频和学习资料发到平板，两端可同步考点和考题修改。见[使用说明](docs/features/device-transfers.md)。
- **按自己的习惯配置**：选择语音模型和 AI 服务，调整存储位置；播放时可开启实时降噪。

AI 筛选可能遗漏重点或产生误判，请结合原视频、课程大纲和教师要求复习。

开发、功能设计、后续计划与验收记录见[文档索引](docs/README.md)。

## 界面一览

### 整理课程

按课程建立文件夹，集中管理课堂录像，随时找到想复习的内容。

<p align="center">
  <a href="docs/screenshots/library.webp"><img src="docs/screenshots/library.webp" width="640" alt="视频库：按文件夹整理课程，查看视频封面与处理状态"></a>
</p>

### 导入并提取重点

导入视频后，选择语音模型和考点提取方案，开始处理。想多找一些重点，或只保留更明确的考点，都可以按需要选择。

<p align="center">
  <a href="docs/screenshots/import.webp"><img src="docs/screenshots/import.webp" width="640" alt="导入与处理：预览课程视频，选择考点提取方案"></a>
</p>

### 按老师的习惯筛选

把“这个过程要掌握”“这部分了解即可”等常用表达加入自定义方案，让重点筛选更贴近课程。

<p align="center">
  <a href="docs/screenshots/recall-scheme.webp"><img src="docs/screenshots/recall-scheme.webp" width="640" alt="自定义考点方案：设置教师常用表达与复习偏好"></a>
</p>

## 下载与安装

1. 在 [最新版本](https://github.com/MatchaParfait/ClassCue-AI/releases/latest) 中下载 `ClassCue-AI-版本-Windows-x64-Setup.exe`。
2. 运行安装器，选择一个空目录。安装器会创建桌面和开始菜单快捷方式。
3. 从安装完成页或快捷方式启动，等待首次准备完成。

也可以下载 `ClassroomVideoStudy-版本-windows-x64.zip` 便携包，完整解压到独立目录，再双击 `启动课堂重点复习.cmd`。

首次启动和下载语音模型需要联网，请预留足够的磁盘空间。

### 源码测试版

体验尚未发布为 Release 的版本时，先安装 Git、Node.js 24 和 Windows WebView2 Runtime，
在可写目录中全新克隆：

```powershell
git clone https://github.com/MatchaParfait/ClassCue-AI.git ClassCue-AI-test
```

进入新目录，双击 `启动课堂重点复习.cmd`。首次启动会准备 Python、依赖和前端页面；
随后重新配置 AI 服务，按需下载 ASR 模型并导入课程。

源码测试阶段只支持在新目录全新安装，不提供通过 `git pull` 保留旧数据的升级流程。
换用新版时先退出旧应用，再克隆到另一个新目录；保留旧目录作为备份，
不复制旧数据库、配置、运行环境或模型缓存，也不将新版绑定到旧应用的外置数据目录。

## 第一次使用

已在 Agent 中连接课程 MCP 并安装 [ClassCue 初始化 Skill](integrations/agent/skills/classcue-setup/SKILL.md) 后，可以直接说「帮我初始化 ClassCue 的本地转写，模型你来决定」。Agent 会按本机硬件准备模型。[课程 MCP 连接说明](docs/features/clip-discussion-mcp.md#首次连接)

1. **准备语音模型**：打开「设置 → ASR 模型」，先点「准备模型」。换用其他模型或设备时，准备好后再保存选择。
2. **配置 AI 服务**：在「设置 → AI 服务」中填写服务商提供的模型名称、API Key 和服务地址，再保存连接。列表为空时先点「新增」。
3. **导入课程视频**：选择单个视频或课程文件夹，确认后开始处理，支持 `mp4`、`mov`、`mkv`、`avi`。
4. **进入重点复习**：处理完成后点击考点回看讲解，把重要内容标出来。

部分模型仅支持 GPU。

**导入会将视频移入软件的视频库**，复制并校验成功后才删除原文件。请先备份重要视频。

### 导出旧版学习资料

原学习资料页已退役。若曾导入讲义或保存框题，可在 ClassCue-AI 安装目录打开 PowerShell，导出原件、附件和题目索引。

```powershell
.\.runtime\venv\Scripts\python.exe -m scripts.export_study_materials .\学习资料备份.zip
```

## 更新与公告

在“设置 → 关于与更新”中检查新版本，也可以开启自动检查。更新安装前会征求你的确认，不会静默安装或强制重启。

该安装流程用于便携发行包。源码测试版按上面的全新克隆方式换用新版，
应用内更新不会覆盖源码目录。

顶栏“公告”可以查看项目通知。新版本和新公告需要联网获取，离线仍可回看已保存的课程和考点。

## 数据与隐私

- 语音识别在本机进行，模型准备完成后可离线生成字幕。
- **AI 筛选需要联网，会把字幕片段发送给你配置的 AI 服务**，不会发送原视频和音频。
- 软件免费开源，AI 服务可能收费，具体以所选服务商为准。
- 更新和公告检查不会上传视频、字幕或 API Key。

请仅处理你有权使用的教学内容，并尊重教师、学生及其他相关人员的隐私。

## 可选：用 Agent 讲解课堂片段

在课堂视频里框选一段，复制讲解指令，粘贴到 Codex 或 DeepSeek Harness 后发送。
Agent 通过本机 MCP 读取所选 PPT 和字幕。[首次连接与使用说明](docs/features/clip-discussion-mcp.md)。

可单独连接 ClassCue 课程 MCP，搜索字幕、读取 PPT、考点和题目，或提交后台转写和批处理任务。
连接方式见[课程 MCP](docs/features/codex-course-tools.md)。工具读取的资料可能进入所选模型服务。

如果常在 B 站找例题，推荐按需安装[「B 站讲解检索」插件](integrations/bilibili/README.md)。
它能批量比较分 P、按考点搜索字幕，并跳到已核实的讲解时间。

## 给学习加一点趣味性

等待课程处理时，也可以看看文字在空间里流动、聚合。字幕空间用立体文字呈现字幕与考点的形成过程，让学习多一点趣味。

这是一个可选的实验功能，默认关闭。在“设置 → 实验功能”中即可观看演示或开启。

<p align="center">
  <a href="docs/screenshots/subtitle-space.webp"><img src="docs/screenshots/subtitle-space.webp" width="640" alt="字幕空间演示：流动的字幕组成立体文字场景"></a>
</p>

AI 分析阶段还可以选择不同的动画主题：

| 奶龙 | GPT | 大肥鱼 |
| :---: | :---: | :---: |
| <img src="docs/screenshots/llm-nailong.webp" width="220" alt="奶龙主题的 AI 分析演示"> | <img src="docs/screenshots/llm-gpt.webp" width="220" alt="GPT 主题的 AI 分析演示"> | <img src="docs/screenshots/llm-dafeiyu.webp" width="220" alt="大肥鱼主题的 AI 分析演示"> |

以上为内置示例演示。切换的是动画主题，不影响考点提取。

## 反馈与建议

欢迎在 [Issues](https://github.com/MatchaParfait/ClassCue-AI/issues) 提出建议或反馈使用问题。请勿公开 API Key、私人字幕、课堂录像及其他个人信息。

## 许可证

本项目采用 [MIT License](LICENSE)。随软件提供的模型与第三方资源保留各自许可证。
