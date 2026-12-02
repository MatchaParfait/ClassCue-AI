# ClassCue-AI

课堂视频重点复习工具。

把长课堂视频整理成可以点击回看的复习重点。在本机生成字幕，借助 AI 筛选考点，减少反复拖动进度条、寻找老师讲解位置的时间。

适合整理课程录像、准备考试，以及复习自己有权处理的教学视频。面向 Windows 10/11 64 位系统，免费开源；AI 服务费用由所选服务商收取。

[下载软件](https://github.com/MatchaParfait/ClassCue-AI/releases/latest) · [反馈问题](https://github.com/MatchaParfait/ClassCue-AI/issues) · [MIT 许可证](LICENSE)

<p align="center">
  <a href="docs/screenshots/review.webp"><img src="docs/screenshots/review.webp" width="720" alt="高等数学示例：用泰勒公式求极限，视频、字幕与考点同屏"></a>
</p>

截图来自实际界面，使用示例课程与演示数据，不代表实际识别效果或处理速度。

## 能做什么

- **自动生成字幕**：在本机识别课堂视频，语音模型按需下载，不必全部安装。
- **筛选复习重点**：提供高、中、低三档召回方案，按需要多找一些重点，或只保留更明确的考点；也可以根据老师的表达习惯自定义方案。
- **点击重点直接回看**：点击考点跳到对应讲解，支持切换上下一个重点、记住播放位置和标注重要程度。
- **跨视频搜索字幕**。输入记得的关键词，在整库或指定课程文件夹里查找，点击结果跳到对应时间。
- **让 Agent 找课和讲题**。通过课程 MCP 查找自己的课堂讲解，也可以安装 B 站插件找同题型的例题。[MCP 与 Skill](#用-mcp-和-skill-找课与讲题)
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

把“这个阶数一定要保留”“这部分了解即可”等课堂常用表达加入自定义方案，让重点筛选更贴近课程。

<p align="center">
  <a href="docs/screenshots/recall-scheme.webp"><img src="docs/screenshots/recall-scheme.webp" width="640" alt="自定义考点方案：设置教师常用表达与复习偏好"></a>
</p>

### 跨视频快速检索关键词

只记得老师说过「泰勒公式」，想不起是哪节课？点击顶栏的「搜索所有视频的字幕」，输入关键词，就能在已生成的字幕中跨视频查找。结果会显示视频名、命中的字幕和时间，点一下就能跳过去回看。

可以把范围缩到一个课程文件夹及其子文件夹。在视频复习页打开搜索时，本视频的命中会优先显示，也可以从结果直接跳到其他视频。

## 用 MCP 和 Skill 找课与讲题

MCP 让 Agent 调用工具，例如查找 ClassCue 视频库里的字幕，或在 B 站搜索视频。Skill 给 Agent 一套做事步骤，例如找到候选片段后读前后文，遇到公式或板书时再看画面，最后给出讲解和回看位置。

### 从自己的课堂找讲解

连接 **ClassCue 课程 MCP** 并使用 `classcue-courses` Skill，就能在对话中按课程或视频找讲解。Agent 可以查视频名称、书签、字幕和已保存的考点与题目，读命中处的上下文，再按需核对已提取的 PPT 或指定时刻的视频画面。定位到相关片段后，会给出课次、时间和回看链接。

如果记不清老师的原话，可以准备本地语义检索模型，并为相关课程的字幕建立索引，让 Agent 按问题的意思查找候选片段，再回到原字幕核对。

> 帮我找高等数学里老师讲「泰勒公式求极限」的地方。重点解释为什么要保留到三次项，再给我回看链接。

[课程 MCP 连接说明](docs/features/clip-discussion-mcp.md#首次连接) · [课程工具说明](docs/features/codex-course-tools.md) · [课程学习 Skill](integrations/agent/skills/classcue-courses/SKILL.md)

### 讲解你框选的课堂片段

已经知道想问的是哪一段时，在复习页点击「讲解片段」，框选时间并勾选要分享的 PPT，再把「复制讲解指令」生成的内容发给 Codex 或 DeepSeek Harness。**片段 MCP** 提供这段字幕和选中的 PPT，`classcue-clip` Skill 指引 Agent 结合材料回答，也可以在允许的范围内补读前后字幕。

[片段 MCP 连接与用法](docs/features/clip-discussion-mcp.md) · [片段讲解 Skill](integrations/agent/skills/classcue-clip/SKILL.md)

### 在 B 站找同题型的例题

在 Codex 安装独立的 **B 站讲解检索插件**后，发一张题图或贴上题干，并请 Agent 去 B 站找讲解。`bilibili-question-search` Skill 会提炼题型和解法关键词，通过 B 站 MCP 搜候选视频、比较分 P，再读取可获取的字幕核对例题条件和关键步骤。有足够依据时，Agent 会给出视频、分 P、可跳转的时间和推荐理由，也可以结合例题讲解原题的思路。关键公式只在板书上而字幕无法核实时，Agent 会标明待核实的部分。

> 在 B 站找一道用泰勒公式处理分子低阶项抵消的极限题，给我讲解的起始时间，再对照这道题讲一遍。

[B 站插件安装与用法](integrations/bilibili/README.md) · [B 站讲解检索 Skill](integrations/bilibili/skills/bilibili-question-search/SKILL.md)

### 通过对话准备模型和处理课程

`classcue-setup` Skill 通过课程 MCP 检查本机硬件和已准备的模型，按需求推荐并准备本地转写模型。课程 MCP 也可以让 ClassCue 在后台给指定视频补字幕、按顺序转写和提取 PPT，或批量提取考点与题目，并在对话里查询任务进度。批量分析会使用应用里配置的 AI 服务，可能产生费用。

> 帮我初始化 ClassCue 的本地转写，模型你来决定。准备好后，给高等数学里还没有字幕的视频补字幕。

[本地转写初始化 Skill](integrations/agent/skills/classcue-setup/SKILL.md) · [课程后台处理说明](docs/features/codex-course-tools.md#使用)

## 下载与安装

**推荐把安装和配置一起交给 Agent。** 用下面「第一次使用」里的指令，让它下载正式发行版、安装并完成本机配置。[跳到安装指令](#第一次使用)

如果你想手动安装，可以按以下步骤操作。

1. 在 [最新版本](https://github.com/MatchaParfait/ClassCue-AI/releases/latest) 中下载 `ClassCue-AI-版本-Windows-x64-Setup.exe`。
2. 运行安装器，选择一个空目录。安装器会创建桌面和开始菜单快捷方式。
3. 从安装完成页或快捷方式启动，等待首次准备完成。

也可以下载 `ClassroomVideoStudy-版本-windows-x64.zip` 便携包，完整解压到独立目录，再双击 `启动课堂重点复习.cmd`。

首次启动和下载语音模型需要联网。如果模型和视频沿用默认位置，建议选择剩余空间超过 20 GB 的磁盘安装。课程视频较多时，还要按视频的总大小多留空间。

## 第一次使用

**第一次用，优先让能操作本机的 Agent 安装和配置。** 直接把下面这段话发给它，下载、安装、选择语音模型和准备依赖都交给它处理。

> 请从 GitHub 仓库 `MatchaParfait/ClassCue-AI` 的 Releases 下载正式 Windows 安装器 `Setup.exe`。运行前先确认安装目录。如果我已经指定目录或同意用默认位置，直接沿用。否则先问我想装在哪个盘或目录，并告诉我，如果模型和视频沿用默认位置，建议该盘剩余空间超过 20 GB，课程视频较多时还要按视频的总大小多留空间。确定位置后，用安装向导选择对应的空目录，或在命令行通过 `/DIR` 指定完整路径，然后安装并启动 ClassCue-AI。
>
> 帮我连接课程 MCP，按本机硬件选择并准备本地转写模型，再用我已有的 AI 服务配置考点提取。能自动完成的步骤请直接做。遇到只有我能完成的操作时，请告诉我在哪里操作。配置完成后，带我走一遍怎么导入课程、生成字幕和回看考点。

首次配置通常由 Agent 代办。如果 AI 服务需要你登录或提供 API Key，让 Agent 指给你看在哪里操作。之后遇到任何用法问题，也可以直接问它，比如「怎么给一整门课补字幕？」或「我只记得一个关键词，怎么找到老师讲的那一段？」[课程 MCP 连接说明](docs/features/clip-discussion-mcp.md#首次连接) · [本地转写初始化 Skill](integrations/agent/skills/classcue-setup/SKILL.md)

**导入会将视频移入软件的视频库**，复制并校验成功后才删除原文件。

## 更新与公告

在“设置 → 关于与更新”中检查新版本，也可以开启自动检查。更新安装前会征求你的确认，不会静默安装或强制重启。

该安装流程用于便携发行包。

顶栏“公告”可以查看项目通知。新版本和新公告需要联网获取，离线仍可回看已保存的课程和考点。

## 数据与隐私

- 语音识别在本机进行，模型准备完成后可离线生成字幕。
- **AI 筛选需要联网，会把字幕片段发送给你配置的 AI 服务**，不会发送原视频和音频。
- 通过 MCP 交给 Agent 的课堂字幕、PPT 或视频画面，由所用客户端处理，可能进入当前模型服务。
- 软件免费开源，AI 服务可能收费，具体以所选服务商为准。
- 更新和公告检查不会上传视频、字幕或 API Key。

请仅处理你有权使用的教学内容，并尊重教师、学生及其他相关人员的隐私。

## 反馈与建议

欢迎在 [Issues](https://github.com/MatchaParfait/ClassCue-AI/issues) 提出建议或反馈使用问题。请勿公开 API Key、私人字幕、课堂录像及其他个人信息。

## 许可证

本项目采用 [MIT License](LICENSE)。随软件提供的模型与第三方资源保留各自许可证。
