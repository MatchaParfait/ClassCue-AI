<p align="center"><img src="frontend/public/favicon.png" width="64" height="64" alt=""></p>

<h1 align="center">ClassCue-AI</h1>

<p align="center"><strong>把长课堂视频变成可以点击回看的复习重点</strong></p>

<p align="center">
  <a href="https://github.com/MatchaParfait/ClassCue-AI/releases/latest">⬇️ 下载 Windows 版</a>
  · <a href="#第一次使用">🚀 第一次使用</a>
  · <a href="https://github.com/MatchaParfait/ClassCue-AI/issues">💬 反馈问题</a>
  · <a href="LICENSE">MIT 许可证</a>
</p>

<p align="center">
  <a href="docs/screenshots/review.webp"><img src="docs/screenshots/review.webp" width="880" alt="高等数学复习页：左侧播放泰勒公式求极限并显示字幕，右侧选中可跳转的考点「一次项抵消后，保留三次项」"></a>
</p>

<p align="center"><sub>《高等数学》演示 · 点击右侧考点「一次项抵消后，保留三次项」，跳到 2:16 回看讲解。点击截图可放大。</sub></p>

ClassCue-AI 在本机生成字幕，再用你配置的 AI 服务从字幕中筛选考点。复习时点击时间点就能跳回原视频，省去反复拖动进度条的时间。软件支持 Windows 10/11 64 位，免费开源。AI 服务费用由所选服务商收取。

## 界面一览

以下截图来自 ClassCue-AI 的实际界面。课件、字幕和考点均为合成演示素材。

### 📚 视频库

按课程建文件夹，在首页查看视频封面、处理状态和考点数量。

<p align="center">
  <a href="docs/screenshots/library.webp"><img src="docs/screenshots/library.webp" width="880" alt="视频库首页：上方是高等数学、线性代数和概率论文件夹，下方是带封面和处理状态的高数视频"></a>
</p>

### ✨ 批量提取考点

在视频库勾选多节课，点击「处理所选」，在同一个面板里安排字幕转录、考点提取和 PPT 提取。

<p align="center">
  <a href="docs/screenshots/processing.webp"><img src="docs/screenshots/processing.webp" width="880" alt="视频库批处理面板：选中三节高数课，可配置字幕转录、PPT 提取和考点召回方案"></a>
</p>

## 能做什么

- **从课堂录像提取考点**。在本机生成字幕，再用 AI 筛选考点和例题。三档召回方案可调整筛选范围，也可以按老师的表达习惯自定义。
- **按考点和字幕回看**。点击考点直达原讲解。只记得关键词时，用顶栏的字幕搜索在全库或指定课程里定位片段。
- **听清课堂讲解**。回放支持实时降噪和最高 2 倍音量增益。老师的声音只录在一侧时，可以选取左声道或右声道，让双耳都能听到。
- **让 Agent 找讲解和例题**。通过课程 MCP 查自己的课堂资料，也可以用独立的 B 站插件找同题型的讲解。详见 [MCP 与 Skill](#用-mcp-和-skill-找课与讲题)。

AI 筛选可能遗漏重点或产生误判，请结合原视频、课程大纲和教师要求复习。

<a name="用-usb-把课程发到平板"></a>

## 安卓平板版（开发中）

日常复习请使用 Windows 版，暂不建议安装安卓版。电脑和平板之间的 USB 传课、考点和题目修改同步还不能稳定配合使用。
本仓库的默认开发构建中，「连接平板」和「发送到平板」只显示开发提示，不会连接设备。电脑上的复习和学习包导入导出不受影响。
想帮忙测试或开发？欢迎到[安卓仓库](https://github.com/MatchaParfait/ClassCue-AI-Android)了解进展，也可以在 [Issues](https://github.com/MatchaParfait/ClassCue-AI-Android/issues) 告诉我们你用的平板型号和遇到的问题。

## 用 MCP 和 Skill 找课与讲题

MCP 让 Agent 调用检索工具。配套的 Skill 告诉 Agent 怎样核对课堂资料、解释题目并给出回看位置。

### 从自己的课堂找讲解

连接 **ClassCue 课程 MCP** 并使用 `classcue-courses` Skill，就能在对话中按课程或视频找讲解。Agent 可以查视频名称、书签、字幕和已保存的考点与题目，读命中处的上下文，再按需核对已提取的 PPT 或指定时刻的视频画面。定位到相关片段后，会给出课次、时间和回看链接。

如果记不清老师的原话，可以让 Agent 按术语、简称和同音候选换词，在原课程范围搜索，再读原字幕和前后文核对。无需另装检索模型。旧版升级后如要查看保留的模型或移除当前库的旧索引，见[旧向量检索缓存说明](docs/retired-vector-search.md)。

> 帮我找高等数学里老师讲「泰勒公式求极限」的地方。重点解释为什么要保留到三次项，再给我回看链接。

下面是在 DeepSeek Harness 里模拟的一次调用。Agent 先用 `search_library` 定位候选片段，再用 `read_transcript` 核对前后字幕，最后解释为什么要保留三次项，并给出 **2:16** 的回看入口。ClassCue MCP 提供字幕和时间等证据，Agent 根据证据组织回答。

<p align="center">
  <a href="docs/screenshots/mcp-harness.webp"><img src="docs/screenshots/mcp-harness.webp" width="880" alt="DeepSeek Harness 模拟调用 ClassCue MCP：展开两条工具调用，先搜索泰勒公式，再读取候选片段的字幕，最后给出 2:16 回看入口"></a>
</p>

<p align="center"><sub>DeepSeek Harness 实际界面，模型回答与 MCP 回执均为模拟数据。</sub></p>

[连接课程 MCP](#连接-classcue-mcp) · [课程学习 Skill](integrations/agent/skills/classcue-courses/SKILL.md)

### 讲解你框选的课堂片段

桌面应用和本机网页版都可以在复习页的视频下方、书签旁点击「讲解片段」。拖动进度条上的两个手柄圈出时间，再点「预览片段」，勾选要分享的 PPT。把「复制讲解指令」生成的内容发给已连接片段 MCP 的 Codex 或 DeepSeek Harness。**片段 MCP** 提供这段字幕和选中的 PPT，`classcue-clip` Skill 指引 Agent 结合材料回答，也可以在允许的范围内补读前后字幕。

[连接片段 MCP](#连接-classcue-mcp) · [片段讲解 Skill](integrations/agent/skills/classcue-clip/SKILL.md)

### 连接 ClassCue MCP

先启动一次 ClassCue，并安装可在 PowerShell 中调用的 Node.js 24 或更新版本。在 ClassCue 安装目录（便携版为解压目录）打开 PowerShell：

| 要连接的工具 | 生成配置 |
| --- | --- |
| 课程 MCP | `.\integrations\agent\connect.ps1 -Scope Courses` |
| 片段 MCP | `.\integrations\agent\connect.ps1` |

- **Codex**：运行表中对应的命令，把输出的配置块加入用户的 `config.toml`（通常在 `~/.codex/`），保留其他配置，再重启 Codex。
- **DeepSeek Harness**：在命令后加上 `-Client DeepSeek`，把输出的列表项加入 `~/.dsh/profiles/desktop/cordis.patch.yml`。如果设置了 `DSH_HOME`，从该目录下找 `profiles/desktop/cordis.patch.yml`。保留已有条目，完全退出客户端后再重新打开。

课程连接配置好后，可以问「用 ClassCue 课程 MCP 列出我视频库里的课程」。片段连接配置好后，发送复习页复制的讲解指令。完整指南见[仓库中的 ClassCue MCP 文档](https://github.com/MatchaParfait/ClassCue-AI/tree/main/integrations/agent)。

### 在 B 站找同题型的例题

在 Codex 安装独立的 **B 站讲解检索插件**后，发一张题图或贴上题干，并请 Agent 去 B 站找讲解。`bilibili-question-search` Skill 会提炼题型和解法关键词，通过 B 站 MCP 搜候选视频、比较分 P，再读取可获取的字幕核对例题条件和关键步骤。有足够依据时，Agent 会给出视频、分 P、可跳转的时间和推荐理由，也可以结合例题讲解原题的思路。关键公式只在板书上而字幕无法核实时，Agent 会标明待核实的部分。

> 在 B 站找一道用泰勒公式处理分子低阶项抵消的极限题，给我讲解的起始时间，再对照这道题讲一遍。

[B 站插件快速安装](integrations/bilibili/README.md#快速安装) · [源码开发与测试](integrations/bilibili/DEVELOPMENT.md)

### 通过对话准备模型和处理课程

`classcue-setup` Skill 通过课程 MCP 检查本机硬件和已准备的模型，按需求推荐并准备本地转写模型。课程 MCP 也可以让 ClassCue 在一次后台任务中给不同课程分别补字幕、提取 PPT 或提取考点与题目，并在对话里查询逐视频进度。明确选用分析时会使用应用里配置的 AI 服务，可能产生费用。

> 帮我初始化 ClassCue 的本地转写，模型你来决定。准备好后，给高等数学里还没有字幕的视频补字幕。

[本地转写初始化 Skill](integrations/agent/skills/classcue-setup/SKILL.md)

## 下载与安装

可以手动安装，也可以把「第一次使用」里的指令发给能操作本机的 Agent。

1. 在 [最新版本](https://github.com/MatchaParfait/ClassCue-AI/releases/latest) 中下载 `ClassCue-AI-版本-Windows-x64-Setup.exe`。
2. 运行安装器，选择一个空目录。安装器会创建桌面和开始菜单快捷方式。
3. 从安装完成页或快捷方式启动，等待首次准备完成。

免安装请选择便携 ZIP：v0.4.0 及更早版本沿用 `ClassroomVideoStudy-版本-windows-x64.zip`；下一版起使用 `ClassCue-AI-版本-Windows-x64-Portable.zip`。完整解压到独立目录，再双击 `启动课堂重点复习.cmd`。

首次启动和下载语音模型需要联网。如果模型和视频沿用默认位置，建议选择剩余空间超过 20 GB 的磁盘安装。课程视频较多时，还要按视频的总大小多留空间。

## 第一次使用

把下面这段话发给能操作本机的 Agent。

> 请从 GitHub 仓库 `MatchaParfait/ClassCue-AI` 的 Releases 下载正式 Windows 安装器 `Setup.exe`。运行前先确认安装目录。我已指定目录或同意默认位置时，直接沿用。否则先问我想装在哪，并提醒我，模型和视频使用默认位置时，该盘建议剩余 20 GB 以上，课程视频较多还要额外预留空间。确认后，选用空目录安装并启动 ClassCue-AI。
>
> 帮我连接课程 MCP，按本机硬件选择并准备本地转写模型，再用我已有的 AI 服务配置考点提取。能自动完成的步骤请直接做。遇到只有我能完成的操作时，请告诉我在哪里操作。配置完成后，带我走一遍怎么导入课程、生成字幕和回看考点。

**本机导入方式**可在「设置 → 存储与导入」中查看和更改。当前开发版未设置时默认「移动到视频库」：新视频复制、校验并登记成功后，才会删除原文件。想保留原文件，请在导入前选择「复制到视频库」。v0.4.0 的默认是复制；升级不会覆盖已经保存的设置。

**新视频请在 ClassCue-AI 桌面应用中导入。** 当前开发版的普通网页不再接收视频文件；已入库的课程仍可在网页复习、搜索字幕和切换已有副视角。课程 MCP 和本机程序化 API 保持兼容。

## 更新与公告

在「设置 → 关于与更新」检查新版本，便携版可在应用内安装更新。顶栏「公告」可查看项目通知。

## 数据与隐私

- 语音识别在本机进行，模型准备完成后可离线生成字幕。
- **AI 筛选需要联网，会把字幕片段发送给你配置的 AI 服务**，不会发送原视频和音频。
- 通过 MCP 交给 Agent 的课堂字幕、PPT 或视频画面，由所用客户端处理，可能进入当前模型服务。
- 更新和公告检查不会上传视频、字幕或 API Key。

请仅处理你有权使用的教学内容，并尊重教师、学生及其他相关人员的隐私。

## 反馈与建议

欢迎在 [Issues](https://github.com/MatchaParfait/ClassCue-AI/issues) 提出建议或反馈使用问题。请勿公开 API Key、私人字幕、课堂录像及其他个人信息。

## 许可证

本项目采用 [MIT License](LICENSE)。随软件提供的模型与第三方资源保留各自许可证。

### 卸载 ClassCue-AI（Windows）

先从托盘退出 ClassCue-AI，然后使用对应的外置入口：

- **安装版**：在 Windows 设置的「已安装的应用」里卸载 ClassCue-AI，或运行安装目录里的 `unins000.exe`。
- **便携 ZIP**：双击解压目录里的 `scripts\Uninstall.exe`。不必启动应用，也不需要联网或先安装 Python。

窗口主项是 **彻底卸载（推荐）**。它会清除本副本的程序、默认课程数据库及已登记的托管视频、设置和密钥、已验证归属的模型、本机缓存和日志等。另有一个默认「否」的 Windows 确认框，取消或关掉不会删。**按默认或手动选择的「移动到视频库」导入后，库内可能是唯一的原视频。先另存备份，或改选保留资料。** 外部原片、单独导出的文件、自定义位置、共享资源和无法核实归属的文件会保留；处理结果会列出留下的位置。

若想保留数据，展开 **高级选项 → 仅卸载程序，保留课程、设置和模型**。静默卸载始终保留这些资料；旧 Setup 仅靠应用内更新不会换掉已有的 Windows 卸载入口，缺少回执的较早 Setup 可走普通保留卸载；已有回执若损坏、或身份无法核实，交接会停止，不按猜测删除。若要重装，Setup 要求选择空目录；如有保留的库，先备份再按应用的数据目录迁移流程接回，不要直接覆盖。

若卸载被文件占用，先关闭占用程序。部分完成后没有撤销；未完成也不会报成功。按错误窗口提供的本机 `Retry.cmd` 可继续同一安装的卸载。请在原恢复目录运行，不要复制或移动恢复文件；身份核对失败会停止操作。成功后助手会移除自己的文件和回执。
