# 文档索引

本目录按用途区分现行实现、开发计划、验收记录和历史方案。
先从下面的入口查找模块，再阅读对应说明；开发计划不代表功能已经交付，
历史测试数量也不代表当前版本刚刚完成了同样的验收。

## 常用入口

| 要做的事 | 阅读入口 |
| --- | --- |
| 安装、使用软件 | [项目说明](../README.md) |
| 配置开发环境、启动、理解源码布局 | [开发指南](development.md)、[贡献指南](../CONTRIBUTING.md) |
| 按功能定位代码、理解函数职责或评估移除影响 | [功能、代码与依赖对照](architecture.md) |
| 查找开发经验与操作体验改进 | [开发心得](development-lessons.md)、[操作体验改进](interaction-improvements.md) |
| 查找 MCP 调用次数、返回格式与宿主传递的优化经验 | [MCP 优化心得](mcp-optimization-lessons.md) |
| 审查测试场景、确认业务预期并推进测试修缮 | [测试审查与修缮计划](plans/test-review-plan.md) |
| 了解两套资料库的用途及退出范围，保留视频区间讨论 | [资料库退役与视频区间讨论保留](plans/material-library-retirement.md) |
| 开发资料阅读、课程归属和手动选题 | [学习资料与手动选题](features/study-materials.md) |
| 安装、调试 DSH 插件及讨论记录同步 | [单题 DSH 桌面桥接](features/dsh-desktop-bridge.md) |
| 安装 Codex 插件、准备原题上下文并回到原讨论 | [Codex 桌面讨论插件](features/codex-desktop-bridge.md) |
| 复制课堂片段指令并连接 Codex 或 DeepSeek Harness | [用 Agent 讲解课堂片段](features/clip-discussion-mcp.md) |
| 单独安装、连接或更新可选 Codex 配套 | [Codex 配套安装与更新](features/codex-plugin-install.md) |
| 在 Codex 检索本地课程、读取字幕和管理转写 | [Codex 课程工具](features/codex-course-tools.md) |
| 查阅 Codex 课程工具的首版设计与修复记录 | [Codex 课程工具第一版草案](plans/codex-course-tools.md) |
| 理解课程、资料与 DSH 工作区的关系 | [DSH 工作区树](features/dsh-workspace-tree.md) |
| 继续设计题目学习记录 | [资料题目与 DSH 学习记录计划](plans/material-question-study-plan.md) |
| 设计副视角语音自动对齐 | [副视角语音自动对齐计划](plans/secondary-view-auto-alignment.md) |
| 查找 ASR 与考点处理规则 | [处理流程](#处理流程) |
| 打包、更新、公告及仓库维护 | [发行指南](releases.md)、[仓库维护](repository-maintenance.md) |

## 目录约定

```text
docs/
  README.md                 文档总入口
  architecture.md           功能、封装入口、数据归属与依赖
  development.md            开发环境与整体说明
  development-lessons.md    可复用的开发经验
  interaction-improvements.md 操作体验的变化与设计考虑
  mcp-optimization-lessons.md MCP 原有问题、优化效果与边界
  releases.md               发行、更新与公告
  repository-maintenance.md 仓库维护
  features/                 现行功能与技术设计
  processing/               ASR、模型准备与考点处理
  api/                      独立接口协议
  plans/                    尚有待开发部分的计划
  validation/               验收清单、阶段结果及验证缺口
  archive/                  已暂停或被替代的方案
  screenshots/              经审阅的产品截图
```

B 站的三份随包说明仍保留原路径：`bilibili-study.md`、
`bilibili-harness-plan.md`、`bilibili-visual-verification.md`。
它们属于现行实现说明；保留路径是为了沿用既有发行清单，
其中带 `plan` 的文件名不表示该功能尚未开发。
上游许可证文件同样保留在原位置。

## 现行功能

| 模块 | 文档 | 内容 |
| --- | --- | --- |
| 学习资料 | [学习资料与手动选题](features/study-materials.md) | 按课程导入资料、连续框选、原文定位、题目版本与接口 |
| Codex 课程工具 | [检索与转写](features/codex-course-tools.md) | MCP 课程范围、字幕证据、播放导航及后台纯转写 |
| DSH 讨论 | [单题桌面桥接](features/dsh-desktop-bridge.md) | 插件安装、题目传输、会话恢复、原生分支与历史同步 |
| DSH 目录 | [工作区树](features/dsh-workspace-tree.md) | 默认根目录、课程、资料来源及单题会话身份 |
| AI 配置 | [AI 服务连接](features/ai-connections.md) | 多连接、请求参数、密钥保存及配置迁移 |
| 桌面运行 | [桌面生命周期](features/desktop-lifecycle.md) | 启动、复用、托盘、停止与重启 |
| 数据身份 | [单视频库结构](features/single-library.md) | 唯一视频库、库身份与路径 |
| 数据迁移 | [目录迁移](features/storage-migration.md) | 媒体、模型和应用数据迁移及恢复 |
| 字幕检索 | [全局字幕搜索](features/frontend-search.md) | 搜索范围、预览、跳转和界面行为 |
| 播放音频 | [播放器降噪](features/gtcrn-playback.md) | GTCRN 运行、音频格式、缓冲和降级 |
| 副视角同步 | [副视角自动对齐](features/secondary-view-alignment.md) | 字幕锚点、有限 ASR、候选确认、任务与撤销 |
| 界面动效 | [导航与动效](features/navigation-motion.md) | 页面切换、动效及减少动画偏好 |
| 分享资料 | [学习资料分享](features/study-sharing.md) | 分享包、视频身份、导入与一致性 |
| 有线交换 | [USB 课程交换](features/device-transfers.md) | 设备连接、Windows 向平板发送及中断续传 |
| 学习修改同步 | [考点与考题同步](features/study-sync.md) | 离线增删改、共同版本、冲突选择与事务回执 |
| B 站讲解 | [检索与字幕核验](bilibili-study.md) | 操作、任务、平台访问及来源许可 |
| 检索控制 | [Harness 设计](bilibili-harness-plan.md) | 候选队列、证据综合、预算和停止 |
| 视觉复核 | [候选截图与题型复核](bilibili-visual-verification.md) | 两版提示词、取帧、判断依据与安全边界 |
| 题目分析 | [题目理解与字幕核验](features/question-evidence-framework.md) | 题图材料、图文分析与搜索接入 |

## 处理流程

| 文档 | 内容 |
| --- | --- |
| [ASR 准备进度](processing/asr-preparation-progress.md) | 模型准备阶段、下载进度和等待时间的含义 |
| [模型下载恢复](processing/model-download-recovery.md) | 暂停、续传、校验与临时文件清理 |
| [ASR 清理](processing/asr-cleanup.md) | 权重和独立运行环境的清理范围 |
| [Qwen 静音处理](processing/qwen-vad.md) | 显式静音跳过选项及原时间轴映射 |
| [FireRed 提前提取](processing/firered-early-llm.md) | 转写期间提前提交 LLM 及缓存恢复 |
| [召回策略](processing/production-recall-modes.md) | 高、中、低召回的判定政策与发布规则 |
| [召回多选与补充识别](processing/recall-processing.md) | 多方案请求、模式断点与已有字幕补充分析 |
| [高级自定义提示词](processing/advanced-recall-prompts.md) | 可编辑内容、固定协议及方案存储 |

## 接口协议

- [跨视频字幕搜索](api/subtitle-search.md)：查询参数、分页、排序、引用及索引。
- 其他接口随对应模块维护，先查看上面的功能说明和 [API 开发入口](../api/README.md)，
  避免为同一接口维护两份不同的规格。

## 开发计划

| 文档 | 当前状态 |
| --- | --- |
| [测试审查与修缮计划](plans/test-review-plan.md) | 维护总索引、扫描规约和分工；先完成小范围修缮试点，再全量扫描和逐模块修缮 |
| [资料库退役与视频区间讨论保留](plans/material-library-retirement.md) | 已完成用途和依赖盘点，删除尚未实施；Codex 区间已实现，DSH 区间待接入 |
| [资料题目与 DSH 学习记录计划](plans/material-question-study-plan.md) | 导入、选题、课程组织和会话桥接已实现；学习记录字段、总结动作与持久化尚未实现 |
| [副视角语音自动对齐计划](plans/secondary-view-auto-alignment.md) | 首版已实现；保留阈值和设计决策，现行行为见功能说明 |
| [Codex 课程工具第一版草案](plans/codex-course-tools.md) | 首版已交付；保留原始设计、后续扩展与修复记录，现行接口以功能说明为准 |

## 验收记录

| 文档 | 如何阅读 |
| --- | --- |
| [视频导入测试审查样例](validation/test-review-video-import.md) | 维护者主要看审核区；Agent 核对测试映射、历史运行和可展开证据，决定记录持续维护 |
| [视频库删除、撤销与重做测试审查](validation/test-review-library-history.md) | D1、D2 主要规则已确认，删除提示局部修改及验证完成；副视频回收与课程绑定待修缮，D3 至 D8 待确认 |
| [B 站 Harness 交付核查](validation/bilibili-harness-validation.md) | 按开发阶段记录已执行测试及当时缺口 |
| [B 站真实链路清单](validation/bilibili-live-test-plan.md) | 检查项与实际完成结果分开，未确认项继续保留 |
| [Codex 课程工具验收](validation/codex-course-tools-validation.md) | 自动化、真实模型工具调用、桌面定位、本地 ASR 与独立审核 |

模块文档中的验证章节保留其命令和阶段结论。需要重新验收时，以当前代码、
实际执行结果和明确的测试范围为准，不能把假模型测试当作模型效果证明。

## 历史方案

| 文档 | 状态与替代方向 |
| --- | --- |
| [旧分类复习资料库](archive/material-library.md) | 已暂停，入口默认隐藏；当前使用独立的资料阅读、整题手动选择及 DSH 讨论流程 |

## 新文档放在哪里

- 已实现功能的行为、接口和故障边界更新对应模块文档，优先维护已有文件。
- 功能入口、模块职责、共用依赖、数据归属或启用状态变化时，同步更新
  [功能、代码与依赖对照](architecture.md)；内部实现调整不要求登记全部函数。
- 可复用的开发经验归入 `development-lessons.md`，操作体验的变化与原因归入
  `interaction-improvements.md`，按主题合并；当前功能规格仍由模块文档维护。
- 新功能计划放入 `plans/`，开头写明已实现与未实现范围；落地后将现行规则归入模块说明。
- 可复用、经过脱敏的验收清单和结论放入 `validation/`，注明日期、环境、范围及未验证项。
- 被替代或暂停的方案放入 `archive/`，保留历史原因并链接当前方案。
- 原始请求、真实资料、截图、运行日志及本机 Agent 审核记录留在已忽略的 `.runtime/`，
  不混入公开文档。
- `prompts/` 中的 Markdown 是运行时提示词，资源目录的 README 说明其自身资源，
  `release/notes.md` 是发行说明，均保留原位置。
- 文件名使用小写英文和连字符，正文及标题默认使用中文；新增、移动后同步此索引和引用链接。
